__author__ = "Sritej K V R <skanakad@cisco.com>"

from copy import copy

from unicon.plugins.iosxr.statemachine import IOSXRSingleRpStateMachine
from unicon.plugins.iosxr.statements import (
    handle_commit_changes,
    handle_failed_config,
)
from unicon.plugins.iosxr.spitfire.patterns import SpitfirePatterns
from unicon.plugins.iosxr.spitfire.statements import SpitfireStatements
from unicon.statemachine import State, Path
from unicon.core.errors import StateMachineError, TimeoutError
from unicon.eal.dialogs import Statement, Dialog
from unicon.utils import AttributeDict
import re
import time

patterns = SpitfirePatterns()
statements = SpitfireStatements()


login_dialog = Dialog([statements.bad_password_stmt,
                       statements.login_incorrect,
                       statements.bmc_login_stmt,
                       statements.password_stmt,
                       statements.login_stmt
                       ])


def attach_module(state_machine, spawn, context):
    spawn.sendline('attach location %s' % context.get('_module_num', '1'))


def remaining_timeout(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Console transition timed out')
    return remaining


def switch_console(state_machine, spawn, timeout=None, context=None, dialog=None):
    deadline = time.monotonic() + (spawn.timeout if timeout is None else timeout)
    source_is_aux = state_machine.current_state in state_machine.AUX_STATES
    confirmed = False

    def confirm(spawn):
        nonlocal confirmed
        confirmed = True
        spawn.sendline('y')

    terminal_statements = [
        Statement(pattern=state.pattern, loop_continue=False)
        for state in state_machine.states
    ]
    dialog = Dialog([Statement(pattern=patterns.fpga_switch_confirm,
                               action=confirm, loop_continue=True,
                               continue_timer=True)] + list(login_dialog) +
                    (list(dialog) if dialog is not None else []) +
                    terminal_statements)
    dialog = Dialog([copy(statement) for statement in dialog])
    for statement in dialog:
        if statement.loop_continue:
            statement.continue_timer = True
    for command in ('\x0f', '\x17'):
        budget = remaining_timeout(deadline)
        # Split the remaining time budget between the two commands
        attempt_deadline = time.monotonic() + (budget / 2 if command == '\x0f' else budget)
        spawn.send(command)
        try:
            spawn.expect(dialog.get_pattern_list(), timeout=min(1, budget / 4),
                         trim_buffer=False, log_timeout=False)
        except TimeoutError:
            spawn.sendline()
        try:
            dialog.process(spawn, context=context,
                           timeout=remaining_timeout(attempt_deadline))
        except TimeoutError:
            if command == '\x17':
                raise
            if not confirmed:
                continue
            dialog.process(spawn, context=context,
                           timeout=remaining_timeout(deadline))
        state_machine.detect_state(spawn, context=context,
                                   timeout=remaining_timeout(deadline))
        if (state_machine.current_state in state_machine.AUX_STATES) != source_is_aux:
            return
    raise StateMachineError('Console switch did not reach the requested console')

class SpitfireSingleRpStateMachine(IOSXRSingleRpStateMachine):
    linux_disambiguation = [
        AttributeDict(dict(
            command='case $XR_EXEC in "1") echo "xr_bash";; *) echo "not xr_bash";; esac',
            pattern=r'^xr_bash$',
            negative_pattern=r'^not xr_bash$',
            possible_states=['xr_bash'])),
        AttributeDict(dict(
            command='case "${TTY_CATEGORY+x}" in x) echo "set";; *) echo "not set";; esac',
            pattern=r'^set$',
            negative_pattern=r'^not set$',
            possible_states=['xr_run', 'xr_bash']))
    ]

    STATE_GLEAN = {
        'xr_bash': linux_disambiguation,
        'bmc': linux_disambiguation,
        'xr_run': linux_disambiguation
    }

    STATE_ALIASES = {'aux': 'bmc'}

    AUX_STATES = ['bmc']

    def __init__(self, hostname=None):
        super().__init__(hostname)

    def create(self):
        xr = State('enable', patterns.enable_prompt)
        xr_config = State('config', patterns.config_prompt)
        xr_bash = State('xr_bash', patterns.xr_bash_prompt)
        xr_run = State('xr_run', patterns.xr_run_prompt)
        xr_env = State('xr_env', patterns.xr_env_prompt)
        module = State('module', patterns.xr_module_prompt)
        bmc = State('bmc', patterns.bmc_prompt)
        bmc.add_state_pattern(patterns.aux_prompt)

        self.add_state(bmc)
        self.add_state(xr)
        self.add_state(xr_config)
        self.add_state(xr_bash)
        self.add_state(xr_run)
        self.add_state(xr_env)
        self.add_state(module)

        config_dialog = Dialog([
           [patterns.commit_changes_prompt, handle_commit_changes, None, True, False],
           [patterns.commit_replace_prompt, 'sendline(yes)', None, True, False],
           [patterns.configuration_failed_message, handle_failed_config, None, True, False]
           ])

        xr_to_xr_bash = Path(xr, xr_bash, "bash" , None)
        self.add_path(xr_to_xr_bash)
        xr_bash_to_xr = Path(xr_bash, xr, "exit", login_dialog)
        self.add_path(xr_bash_to_xr)

        xr_to_xr_run = Path(xr, xr_run, "run" , None)
        self.add_path(xr_to_xr_run)
        xr_run_to_xr = Path(xr_run, xr, "exit", login_dialog)
        self.add_path(xr_run_to_xr)

        xr_to_xr_config = Path(xr, xr_config, 'configure terminal', None)
        self.add_path(xr_to_xr_config)
        xr_config_to_xr = Path(xr_config, xr, 'end', config_dialog)
        self.add_path(xr_config_to_xr)

        xr_bash_to_xr_env = Path(xr_bash, xr_env, "xrenv", None)
        self.add_path(xr_bash_to_xr_env)
        xr_env_to_xr_bash = Path(xr_env, xr_bash, "exit", None)
        self.add_path(xr_env_to_xr_bash)

        xr_run_to_xr_env = Path(xr_run, xr_env, "xrenv", None)
        self.add_path(xr_run_to_xr_env)
        xr_env_to_xr_run = Path(xr_env, xr_run, "exit", None)
        self.add_path(xr_env_to_xr_run)

        enable_to_module = Path(xr, module, attach_module, None)
        module_to_enable = Path(module, xr, 'exit', None)
        self.add_path(enable_to_module)
        self.add_path(module_to_enable)

        self.add_default_statements(self.default_commands)


    def glean_state(self, spawn, possible_states, context=None, timeout=None,
                    dialog=None):
        """Narrow candidate states using explicit positive or negative probe markers."""
        deadline = time.monotonic() + (spawn.timeout if timeout is None else timeout)
        remaining_states = {state.name for state in possible_states}
        if len(remaining_states) == 1:
            self.update_cur_state(remaining_states.pop())
            return
        glean_command_map = {}
        state_patterns = [state.pattern for state in possible_states]
        for state in possible_states:
            for glean_data in self.STATE_GLEAN.get(state.name, []):
                probes = glean_command_map.setdefault(glean_data.command, [])
                if glean_data not in probes:
                    probes.append(glean_data)

        if not glean_command_map:
            raise StateMachineError('Unable to detect state, multiple states possible and no glean data available')

        for glean_cmd, probes in glean_command_map.items():
            if not any(remaining_states.intersection(probe.possible_states)
                       for probe in probes):
                continue
            glean_dialog = Dialog(
                (list(dialog) if dialog is not None else []) +
                [Statement(pattern) for pattern in state_patterns])

            budget = remaining_timeout(deadline)
            spawn.sendline(glean_cmd)
            result = glean_dialog.process(spawn, context=context,
                                          timeout=budget)
            if not result:
                raise StateMachineError('No result from state glean command')
            output_lines = result.match_output.splitlines()
            for probe in probes:
                positive_match = any(re.fullmatch(probe.pattern, line.strip())
                                     for line in output_lines)
                negative_match = any(re.fullmatch(probe.negative_pattern, line.strip())
                                     for line in output_lines)
                if positive_match == negative_match:
                    reason = 'Conflicting' if positive_match else 'Missing'
                    raise StateMachineError(f'{reason} state glean markers for {glean_cmd!r}')
                if positive_match:
                    remaining_states.intersection_update(probe.possible_states)
                elif negative_match:
                    remaining_states.difference_update(probe.possible_states)
            if not remaining_states:
                raise StateMachineError('All candidate states ruled out by glean output')
            if len(remaining_states) == 1:
                self.update_cur_state(remaining_states.pop())
                return
        raise StateMachineError(f'Unable to resolve candidate states: {sorted(remaining_states)}')

    def detect_state(self, spawn, context=None, timeout=None, dialog=None):
        result = spawn.match
        if result:
            matches = [state for state in self.states
                       if re.search(state.pattern, result.match_output, re.DOTALL)]
            if len(matches) > 1:
                return self.glean_state(spawn, matches, context=context,
                                        timeout=timeout, dialog=dialog)
            if len(matches) == 1:
                self.update_cur_state(matches[0].name)
                return
        return super().detect_state(spawn, context=context or AttributeDict())

    def _detect_state(self, spawn, context=None, **kwargs):
        timeout = kwargs.get('timeout')
        deadline = time.monotonic() + (spawn.timeout if timeout is None else timeout)
        # Detect the current state based on the state prompts
        result = super().go_to('any', spawn, context=context, **kwargs)

        self.detect_state(spawn, context=context,
                          timeout=remaining_timeout(deadline),
                          dialog=kwargs.get('dialog'))
        self.get_state(self.current_state)
        return result

    def go_to(self, to_state, spawn, context=None, **kwargs):
        timeout = kwargs.get('timeout')
        deadline = time.monotonic() + (spawn.timeout if timeout is None else timeout)
        # Resolve the target state alias if applicable.
        # The primary use case is for 'aux' vs 'bmc' states, where the state navigation is identical,
        # but are functionally different states/usages. Whether the state transition places us on
        # 'bmc' or 'aux' is dependent on the SW and HW version/configuration.
        requested_states = to_state if isinstance(to_state, list) else [to_state]
        requested_states = [self.STATE_ALIASES.get(state, state)
                            for state in requested_states]
        if not requested_states:
            raise StateMachineError('No target states specified')
        target_states = []
        for state in requested_states:
            if state == 'any':
                # 'any' is treated as any non-aux state since all the known state transitions are within non-aux states
                target_states.extend(state.name for state in self.states
                                     if state.name not in self.AUX_STATES)
            else:
                target_states.append(self.get_state(state).name)
        spawn.log.debug('statemachine goto: {} -> {} (alias: {})'.format(self.current_state, target_states, to_state))

        # State is unknown on initial connection
        result = None
        if self.current_state == 'generic' or 'any' in requested_states:
            kwargs['timeout'] = remaining_timeout(deadline)
            result = self._detect_state(spawn, context=context, **kwargs)

        current_is_aux = self.current_state in self.AUX_STATES
        same_console_targets = [state for state in target_states
                                if (state in self.AUX_STATES) == current_is_aux]
        if not same_console_targets:
            spawn.log.debug(f'Swapping console due to AUX state transition ({self.current_state} -> {target_states})')
            switch_console(self, spawn, timeout=remaining_timeout(deadline),
                           context=context,
                           dialog=kwargs.get('dialog'))

            if (self.current_state in self.AUX_STATES) == current_is_aux:
                raise StateMachineError('Console switch did not reach the requested console')
            same_console_targets = target_states

        if self.current_state in same_console_targets:
            return result
        target_state = (same_console_targets if isinstance(to_state, list)
                        else same_console_targets[0])
        kwargs['timeout'] = remaining_timeout(deadline)
        return super().go_to(target_state, spawn, context=context, **kwargs)


class SpitfireDualRpStateMachine(SpitfireSingleRpStateMachine):

    def __init__(self, hostname=None):
        super().__init__(hostname)

    def create(self):
        super().create()

        standby_locked = State('standby_locked', patterns.standby_prompt)
        self.add_state(standby_locked)
