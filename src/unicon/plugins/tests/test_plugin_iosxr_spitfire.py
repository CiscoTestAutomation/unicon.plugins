"""
Unittests for IOSXR/SPITFIRE plugin

Uses the mock_device.py script to test IOSXR plugin.

"""

__author__ = "Sritej K V R <skanakad@cisco.com>"

import os
import re
import shlex
import sys
import unittest
from unittest.mock import patch, Mock, call

from pyats.topology import loader

import unicon
from unicon import Connection
from unicon.plugins.tests.mock.mock_device_iosxr_spitfire import MockDeviceTcpWrapperSpitfire
from unicon.plugins.iosxr.spitfire.settings import SpitfireSettings
from unicon.eal.dialogs import Dialog
from unicon.eal.expect import Spawn
from unicon.core.errors import CredentialsExhaustedError, StateMachineError, TimeoutError
from unicon.mock.mock_device import mockdata_path
import unicon.plugins
import unicon.plugins.iosxr.spitfire.statemachine as spitfire_sm
import unicon.plugins.iosxr.spitfire.service_implementation as spitfire_services

patch.TEST_PREFIX = ('test', 'setUp', 'tearDown')

unicon.settings.Settings.POST_DISCONNECT_WAIT_SEC = 0
unicon.settings.Settings.GRACEFUL_DISCONNECT_WAIT_SEC = 0.2


class TestSpitfireConsoleCredentials(unittest.TestCase):

    def test_first_credential_retried_then_remaining_credentials_exhausted(self):
        script = '''
import sys

print('READY', end='', flush=True)
if sys.argv[1] == 'password':
    input('Password: ')
    print('Login incorrect', flush=True)
while True:
    username = input('ios login: ')
    password = input('Password: ')
    if sys.argv[2] == 'success' and username == 'third-user' and password == 'third-password':
        print('[ios:~]$', end='', flush=True)
        sys.stdin.readline()
        break
    print('Login incorrect', flush=True)
'''
        cases = [(None, ['first']),
                 (None, ['first', 'second', 'third']),
                 ('first', ['first', 'second', 'third']),
                 ('second', ['first', 'second', 'third'])]
        for saved, names in cases:
            for password_first, succeed in ((False, False), (True, False), (True, True)):
                with self.subTest(saved=saved, names=names, password_first=password_first,
                                  succeed=succeed):
                    credentials = {
                        name: {'username': name + '-user', 'password': name + '-password'}
                        for name in ('first', 'second', 'third')
                    }
                    context = {
                        'credentials': credentials,
                        'login_creds': names,
                        'cred_list': names,
                        'default_cred_name': 'first',
                        'fallback_creds': [],
                    }
                    if saved:
                        credentials['current_credentials'] = credentials[saved]
                        context['previous_credential'] = saved
                    initial = saved or 'first'
                    order = [initial, initial] + [name for name in context['cred_list']
                                                   if name != initial]
                    expected = []
                    for index, name in enumerate(order):
                        if index or not password_first:
                            expected.append(call(credentials[name]['username']))
                        expected.append(call(credentials[name]['password']))
                    spawn = Spawn('{} -u -c {} {} {}'.format(
                        shlex.quote(sys.executable), shlex.quote(script),
                        'password' if password_first else 'username',
                        'success' if succeed else 'failure'))
                    try:
                        spawn.expect('READY', timeout=3)
                        with patch.object(spawn, 'sendline', wraps=spawn.sendline) as sendline:
                            dialog = Dialog(list(spitfire_sm.login_dialog) + [
                                spitfire_sm.Statement(pattern=spitfire_sm.patterns.aux_prompt)])
                            if succeed and 'third' in names:
                                result = dialog.process(spawn, context=context, timeout=5)
                                self.assertIn('[ios:~]$', result.match_output)
                            else:
                                with self.assertRaises(CredentialsExhaustedError):
                                    dialog.process(spawn, context=context, timeout=5)
                            self.assertEqual(sendline.call_args_list, expected)
                    finally:
                        spawn.close()


class TestSpitfireConsoleStateMachine(unittest.TestCase):

    def setUp(self):
        self.sm = spitfire_sm.SpitfireSingleRpStateMachine('Router')
        self.spawn = Mock(timeout=17)
        self.context = {'test': True}
        self.clock = patch.object(spitfire_sm.time, 'monotonic', return_value=0)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def test_glean_multiline_output(self):
        command = self.sm.STATE_GLEAN['bmc'][0].command
        self.assertIs(self.sm.STATE_GLEAN['bmc'], self.sm.STATE_GLEAN['xr_bash'])
        for marker, expected in [('not xr_bash', 'bmc'), ('xr_bash', 'xr_bash')]:
            for newline in ('\n', '\r\n'):
                with self.subTest(marker=marker, newline=newline):
                    self.sm.update_cur_state('xr_bash' if expected == 'bmc' else 'bmc')
                    self.spawn.reset_mock()
                    output = newline.join([command, marker, '[ios:~]$ '])
                    extra_dialog = Dialog([])
                    with patch.object(spitfire_sm, 'Dialog') as dialog:
                        dialog.return_value.process.return_value = Mock(match_output=output)
                        self.sm.glean_state(
                            self.spawn, [self.sm.get_state('bmc'), self.sm.get_state('xr_bash')],
                            context=self.context, timeout=4, dialog=extra_dialog)
                        dialog.return_value.process.assert_called_once_with(
                            self.spawn, context=self.context, timeout=4)
                    self.assertEqual(self.sm.current_state, expected)
                    self.spawn.sendline.assert_called_once_with(command)

    def test_glean_rejects_missing_or_conflicting_markers_without_switching(self):
        self.sm.learn_hostname = True
        self.sm.learn_pattern = SpitfireSettings().DEFAULT_LEARNED_HOSTNAME
        prompt = '[node0_RP0_CPU0:~]$'
        self.spawn.match = Mock(match_output=prompt)
        probes = self.sm.STATE_GLEAN['xr_run']
        for probe_index, (positive, negative) in enumerate(
                [('xr_bash', 'not xr_bash'), ('set', 'not set')]):
            cases = [('', 'Missing'),
                     ('command not found', 'Missing'),
                     ('unexpected ' + positive, 'Missing'),
                     (positive[:-1], 'Missing'),
                     (negative[:-1], 'Missing'),
                     (positive + '\n' + negative, 'Conflicting'),
                     (negative + '\n' + positive, 'Conflicting')]
            for output, reason in cases:
                for newline in ('\n', '\r\n'):
                    with self.subTest(probe=probe_index, output=output, newline=newline):
                        self.sm.update_cur_state('xr_run')
                        self.spawn.reset_mock()
                        responses = []
                        if probe_index:
                            responses.append(Mock(match_output=newline.join(
                                [probes[0].command, 'not xr_bash', prompt])))
                        responses.append(Mock(match_output=newline.join(
                            [probes[probe_index].command, output.replace('\n', newline), prompt])))
                        with patch.object(Dialog, 'process', side_effect=responses), \
                                patch.object(spitfire_sm.IOSXRSingleRpStateMachine, 'go_to'), \
                                patch.object(spitfire_sm, 'switch_console') as switch:
                            with self.assertRaisesRegex(StateMachineError, reason + ' state glean markers'):
                                self.sm.go_to('any', self.spawn, context=self.context, timeout=4)
                            switch.assert_not_called()
                        self.assertEqual(self.sm.current_state, 'xr_run')
                        self.spawn.send.assert_not_called()
                        self.assertEqual(self.spawn.sendline.call_args_list,
                                         [call(probe.command) for probe in probes[:probe_index + 1]])

    def test_glean_without_probe_data(self):
        with self.assertRaisesRegex(StateMachineError, 'no glean data'):
            self.sm.glean_state(
                self.spawn, [self.sm.get_state('enable'), self.sm.get_state('config')])
        self.spawn.sendline.assert_not_called()

    def test_glean_single_candidate_needs_no_probe(self):
        self.sm.glean_state(self.spawn, [self.sm.get_state('enable')])
        self.assertEqual(self.sm.current_state, 'enable')
        self.spawn.sendline.assert_not_called()

    def test_glean_passive_hostname_learning(self):
        self.sm.learn_hostname = True
        self.sm.learn_pattern = SpitfireSettings().DEFAULT_LEARNED_HOSTNAME
        self.spawn.match = Mock(match_output='[node0_RP0_CPU0:~]$')
        candidates = [state.name for state in self.sm.states
                      if re.search(state.pattern, self.spawn.match.match_output, re.DOTALL)]
        self.assertEqual(candidates, ['bmc', 'xr_bash', 'xr_run'])
        cases = [('xr_bash', ['xr_bash']),
                 ('xr_run', ['not xr_bash', 'set']),
                 ('bmc', ['not xr_bash', 'not set'])]
        for expected, markers in cases:
            for newline in ('\n', '\r\n'):
                with self.subTest(expected=expected, newline=newline):
                    self.sm.update_cur_state('enable')
                    self.spawn.reset_mock()
                    commands = [probe.command for probe in
                                self.sm.STATE_GLEAN[expected][:len(markers)]]
                    responses = [Mock(match_output=newline.join(
                        [command, marker, '[node0_RP0_CPU0:~]$']))
                        for command, marker in zip(commands, markers)]
                    with patch.object(Dialog, 'process', side_effect=responses) as process:
                        self.sm.detect_state(self.spawn, context=self.context, timeout=4)
                    self.assertEqual(self.sm.current_state, expected)
                    self.assertEqual(self.spawn.sendline.call_args_list,
                                     [call(command) for command in commands])
                    self.assertEqual(process.call_args_list,
                                     [call(self.spawn, context=self.context, timeout=4)] * len(markers))
                    self.spawn.send.assert_not_called()

    def test_glean_skips_irrelevant_probe(self):
        with patch.object(Dialog, 'process', return_value=Mock(
                match_output='set\r\n[node0_RP0_CPU0:~]$')):
            self.sm.glean_state(
                self.spawn, [self.sm.get_state('bmc'), self.sm.get_state('xr_run')])
        self.assertEqual(self.sm.current_state, 'xr_run')
        self.spawn.sendline.assert_called_once_with(self.sm.STATE_GLEAN['xr_run'][1].command)

    def test_glean_rejects_missing_result(self):
        self.sm.update_cur_state('enable')
        with patch.object(Dialog, 'process', return_value=None):
            with self.assertRaisesRegex(StateMachineError, 'No result'):
                self.sm.glean_state(
                    self.spawn, [self.sm.get_state('bmc'), self.sm.get_state('xr_bash')])
        self.assertEqual(self.sm.current_state, 'enable')

    def test_glean_rejects_unresolved_candidates(self):
        self.sm.update_cur_state('enable')
        responses = [Mock(match_output=marker + '\r\n[ios:~]$')
                     for marker in ('not xr_bash', 'not set')]
        with patch.object(Dialog, 'process', side_effect=responses):
            with self.assertRaisesRegex(StateMachineError, 'Unable to resolve'):
                self.sm.glean_state(self.spawn, [self.sm.get_state(name)
                    for name in ('bmc', 'xr_bash', 'xr_run', 'xr_env')])
        self.assertEqual(self.sm.current_state, 'enable')

    def test_glean_applies_all_rules_for_shared_command(self):
        for second_states, expected in [(['xr_run'], 'xr_run'), (['bmc'], None)]:
            with self.subTest(second_states=second_states):
                probes = [spitfire_sm.AttributeDict(dict(
                    command='probe', pattern=r'^set$', negative_pattern=r'^not set$',
                    possible_states=states))
                    for states in (['xr_bash', 'xr_run'], second_states)]
                self.sm.update_cur_state('enable')
                self.spawn.reset_mock()
                data = {name: probes for name in ('bmc', 'xr_bash', 'xr_run')}
                with patch.object(self.sm, 'STATE_GLEAN', data), \
                        patch.object(Dialog, 'process', return_value=Mock(match_output='set\r\n[ios:~]$')):
                    states = [self.sm.get_state(name) for name in data]
                    if expected:
                        self.sm.glean_state(self.spawn, states)
                    else:
                        with self.assertRaisesRegex(StateMachineError, 'All candidate states ruled out'):
                            self.sm.glean_state(self.spawn, states)
                self.assertEqual(self.sm.current_state, expected or 'enable')
                self.spawn.sendline.assert_called_once_with('probe')

    def test_glean_commands_share_timeout(self):
        commands = [probe.command for probe in self.sm.STATE_GLEAN['xr_run']]
        for first_duration in (3, 4):
            with self.subTest(first_duration=first_duration):
                elapsed = [0]
                budgets = []
                self.sm.update_cur_state('enable')
                self.spawn.reset_mock()

                def process(spawn, **kwargs):
                    budgets.append(kwargs['timeout'])
                    marker = 'not xr_bash' if len(budgets) == 1 else 'set'
                    elapsed[0] += first_duration if len(budgets) == 1 else 1
                    return Mock(match_output=marker + '\r\n[node0_RP0_CPU0:~]$')

                states = [self.sm.get_state(name) for name in ('bmc', 'xr_bash', 'xr_run')]
                with patch.object(spitfire_sm.time, 'monotonic', side_effect=lambda: elapsed[0]), \
                        patch.object(Dialog, 'process', side_effect=process):
                    if first_duration == 4:
                        with self.assertRaises(TimeoutError):
                            self.sm.glean_state(self.spawn, states, timeout=4)
                    else:
                        self.sm.glean_state(self.spawn, states, timeout=4)
                self.assertEqual(budgets, [4] if first_duration == 4 else [4, 1])
                self.assertEqual(self.sm.current_state, 'enable' if first_duration == 4 else 'xr_run')
                self.assertEqual(self.spawn.sendline.call_args_list,
                                 [call(command) for command in commands[:len(budgets)]])

    def test_service_detection_gleans_ambiguous_prompt(self):
        for current in ('enable', 'bmc', 'xr_bash'):
            for expected in ('bmc', 'xr_bash'):
                with self.subTest(current=current, expected=expected):
                    self.sm.update_cur_state(current)
                    self.spawn.match = Mock(match_output='bash\r\n[ios:~]$')
                    marker = 'not xr_bash' if expected == 'bmc' else 'xr_bash'
                    with patch.object(Dialog, 'process', return_value=Mock(
                            match_output=marker + '\r\n[ios:~]$')):
                        self.sm.detect_state(self.spawn, self.context)
                    self.assertEqual(self.sm.current_state, expected)

    def test_standby_detection_matches_entire_buffer(self):
        banner = ' This (D)RP Node is not ready or active for login /configuration '
        sm = spitfire_sm.SpitfireDualRpStateMachine('Router')
        for suffix in ('\r\n\r\n', '\r\nadditional console output\r\n'):
            with self.subTest(suffix=suffix):
                output = 'Connected to console\r\n\r\n' + banner + suffix
                sm.update_cur_state('enable')
                self.spawn.match = Mock(match_output=output)
                with patch.object(sm, 'go_to') as retry, \
                        patch.object(sm, 'glean_state') as glean:
                    sm.detect_state(self.spawn, context=self.context)
                    retry.assert_not_called()
                    glean.assert_not_called()
                self.assertEqual(sm.current_state, 'standby_locked')
                self.assertEqual(self.spawn.match.match_output, output)
        self.spawn.sendline.assert_not_called()

    def test_standby_discovery_does_not_recurse(self):
        banner = '\r\n This (D)RP Node is not ready or active for login /configuration \r\n\r\n'
        script = ('import sys; sys.stdout.write({!r}); '
                  'sys.stdout.flush(); sys.stdin.readline()').format(banner)
        spawn = Spawn('{} -u -c {}'.format(
            shlex.quote(sys.executable), shlex.quote(script)))
        sm = spitfire_sm.SpitfireDualRpStateMachine('Router')
        try:
            with patch.object(sm, 'go_to', wraps=sm.go_to) as go_to, \
                    patch.object(spawn, 'sendline', wraps=spawn.sendline) as sendline:
                sm.go_to('any', spawn, context=self.context, timeout=3)
                go_to.assert_called_once()
                sendline.assert_not_called()
            self.assertEqual(sm.current_state, 'standby_locked')
            self.assertIn('not ready or active', spawn.match.match_output)
        finally:
            spawn.close()

    def test_fpga_confirmation_pattern(self):
        pattern = spitfire_sm.patterns.fpga_switch_confirm
        for port in ('MAIN', 'AUX'):
            for suffix in ('', '\r\n', '\x00\x00\x00\r\n\x00'):
                with self.subTest(port=port, suffix=suffix):
                    output = ('\x00\r\n' + '\x00' * 37 +
                              'FPGA: Switching console to {} port? (y/n)'.format(port) + suffix)
                    self.assertIsNotNone(re.search(pattern, output, re.DOTALL))
        for output in ('Proceed? (y/n)',
                       'FPGA: Switching console to MAIN port? (y/',
                       'FPGA: Timeout waiting for console switching response'):
            with self.subTest(output=output):
                self.assertIsNone(re.search(pattern, output, re.DOTALL))


    def test_console_round_trip_preserves_primary_state(self):
        for state in ('enable', 'config', 'xr_bash', 'xr_run', 'xr_env', 'module'):
            with self.subTest(state=state):
                self.sm.update_cur_state(state)
                self.spawn.reset_mock()
                detections = iter(['bmc', state])

                def detect(spawn, **kwargs):
                    self.sm.update_cur_state(next(detections))

                with patch.object(self.sm, '_detect_state', side_effect=detect), \
                        patch.object(spitfire_sm, 'switch_console',
                                     side_effect=lambda *args, **kwargs: detect(self.spawn)) as swap, \
                        patch.object(spitfire_sm.IOSXRSingleRpStateMachine, 'go_to') as parent:
                    self.sm.go_to('aux', self.spawn, context=self.context, timeout=4)
                    self.assertEqual(self.sm.current_state, 'bmc')
                    self.sm.go_to(state, self.spawn, context=self.context, timeout=4)
                    self.assertEqual(self.sm.current_state, state)
                    self.assertEqual(swap.call_args_list, [
                        call(self.sm, self.spawn, timeout=4, context=self.context, dialog=None),
                        call(self.sm, self.spawn, timeout=4, context=self.context, dialog=None)])
                    parent.assert_not_called()
                self.spawn.sendline.assert_not_called()

    def test_initial_detection_and_any(self):
        cases = [
            ('generic', 'any', ['config'], 0, 'config'),
            ('generic', 'aux', ['bmc'], 0, 'bmc'),
            ('generic', 'any', ['bmc', 'xr_bash'], 1, 'xr_bash'),
            ('generic', 'aux', ['config', 'bmc'], 1, 'bmc'),
            ('config', 'any', ['config'], 0, 'config'),
            ('bmc', 'any', ['bmc', 'config'], 1, 'config'),
        ]
        for initial, target, observed, swap_count, expected in cases:
            with self.subTest(initial=initial, target=target, observed=observed):
                sm = spitfire_sm.SpitfireSingleRpStateMachine('Router')
                if initial != 'generic':
                    sm.update_cur_state(initial)
                detections = iter(observed)
                events = []

                def detect(spawn, **kwargs):
                    state = next(detections)
                    events.append(state)
                    sm.update_cur_state(state)

                def switch(*args, **kwargs):
                    events.append('swap')
                    detect(self.spawn)

                with patch.object(sm, '_detect_state', side_effect=detect) as detection, \
                        patch.object(spitfire_sm, 'switch_console',
                                     side_effect=switch) as swap, \
                        patch.object(spitfire_sm.IOSXRSingleRpStateMachine, 'go_to') as parent:
                    sm.go_to(target, self.spawn)
                    self.assertEqual(sm.current_state, expected)
                    self.assertEqual(detection.call_count, len(observed) - swap_count)
                    self.assertEqual(swap.call_count, swap_count)
                    self.assertEqual(events, [observed[0], 'swap', observed[1]]
                                     if swap_count else observed)
                    parent.assert_not_called()

    def test_same_console_list_targets_and_alias_noop(self):
        cases = [('bmc', 'aux'), ('bmc', 'bmc'),
                 ('bmc', ['config', 'aux']), ('config', ['aux', 'config'])]
        for state, target in cases:
            with self.subTest(state=state, target=target):
                self.sm.update_cur_state(state)
                with patch.object(spitfire_sm, 'switch_console') as swap, \
                        patch.object(spitfire_sm.IOSXRSingleRpStateMachine, 'go_to') as parent:
                    self.sm.go_to(target, self.spawn)
                    self.assertEqual(self.sm.current_state, state)
                    swap.assert_not_called()
                    parent.assert_not_called()

    def test_list_detects_same_console_targets(self):
        self.sm.add_state(spitfire_sm.State('isolated', r'isolated#'))
        self.sm.update_cur_state('xr_env')
        targets = ['isolated', 'module', 'xr_bash', 'aux']
        with patch.object(spitfire_sm, 'switch_console') as swap, \
                patch.object(spitfire_sm.IOSXRSingleRpStateMachine, 'go_to') as parent:
            self.sm.go_to(targets, self.spawn, timeout=4)
            parent.assert_called_once_with(['isolated', 'module', 'xr_bash'],
                                           self.spawn, context=None, timeout=4)
            swap.assert_not_called()
        self.assertEqual(targets, ['isolated', 'module', 'xr_bash', 'aux'])

    def test_go_to_preserves_positional_and_keyword_context(self):
        for target in ('module', ['module']):
            for positional in (True, False):
                with self.subTest(target=target, positional=positional):
                    self.sm.update_cur_state('enable')
                    with patch.object(spitfire_sm.IOSXRSingleRpStateMachine, 'go_to') as parent:
                        if positional:
                            self.sm.go_to(target, self.spawn, self.context, timeout=4)
                        else:
                            self.sm.go_to(target, self.spawn, context=self.context, timeout=4)
                        parent.assert_called_once_with(
                            target, self.spawn, context=self.context, timeout=4)
                        self.assertIs(parent.call_args.kwargs['context'], self.context)

    def test_parent_detection_fallback_accepts_positional_context(self):
        self.sm.update_cur_state('enable')
        self.sm.prompt_recovery = False
        self.spawn.match = Mock(match_output='This (D)RP Node is not ready or active for login /configuration')
        with patch.object(self.sm, '_detect_state') as detect:
            self.sm.detect_state(self.spawn, context=self.context)
        self.spawn.sendline.assert_called_once_with()
        detect.assert_called_once()
        self.assertIs(detect.call_args.kwargs['context'], self.context)

    def test_failed_swap_does_not_route(self):
        for source, target in [('bmc', 'any'), ('config', 'aux')]:
            with self.subTest(source=source, target=target):
                self.sm.update_cur_state(source)
                with patch.object(self.sm, '_detect_state'), \
                        patch.object(spitfire_sm, 'switch_console') as swap, \
                        patch.object(spitfire_sm.IOSXRSingleRpStateMachine, 'go_to') as parent:
                    with self.assertRaisesRegex(StateMachineError, 'Console switch'):
                        self.sm.go_to(target, self.spawn)
                    swap.assert_called_once()
                    parent.assert_not_called()

    def test_invalid_targets_do_not_send_commands(self):
        for target in ([], 'missing', ['aux', 'missing']):
            with self.subTest(target=target), patch.object(spitfire_sm, 'switch_console') as swap:
                with self.assertRaises(StateMachineError):
                    self.sm.go_to(target, self.spawn)
                swap.assert_not_called()
        self.spawn.send.assert_not_called()
        self.spawn.sendline.assert_not_called()

    def test_detect_state_disambiguates_without_public_any(self):
        extra_dialog = Dialog([])
        self.sm.update_cur_state('bmc')
        self.spawn.match = Mock(match_output='[ios:~]$')
        with patch.object(spitfire_sm.IOSXRSingleRpStateMachine, 'go_to') as parent, \
                patch.object(self.sm, 'glean_state') as glean, \
                patch.object(self.sm, 'go_to') as public_go_to:
            self.sm._detect_state(self.spawn, context=self.context, timeout=4,
                                  dialog=extra_dialog)
            parent.assert_called_once_with('any', self.spawn, context=self.context,
                                           timeout=4, dialog=extra_dialog)
            glean.assert_called_once_with(
                self.spawn, [self.sm.get_state('bmc'), self.sm.get_state('xr_bash')],
                context=self.context, timeout=4, dialog=extra_dialog)
            public_go_to.assert_not_called()

    def test_bmc_prompt_with_kernel_logs(self):
        pattern = spitfire_sm.patterns.bmc_prompt
        prompt = 'root@spitfire-arm:~# '
        log = "[52812.440000] integrity: Request for unknown key 'id:42552d07' err -11"
        prefix = 'command output\r\n'
        for newline in ('\n', '\r\n', '\r\r\n'):
            for separator in ('', newline):
                for suffix in ('', newline):
                    with self.subTest(newline=newline, separator=separator, suffix=suffix):
                        output = prefix + prompt + separator + newline.join([log] * 5) + suffix
                        match = re.search(pattern, output, re.DOTALL)
                        self.assertIsNotNone(match)
                        self.assertEqual(match.group(1), prefix)
        for output in (prompt, prompt + '\r\n', log + '\r\n' + prompt):
            with self.subTest(output=output):
                self.assertIsNotNone(re.search(pattern, output, re.DOTALL))
        for output in (log, prompt + 'echo pending\r\npending\r\n' + log,
                       prompt + '\r\nRP/0/RP0/CPU0:Router#',
                       prompt + '\r\n[ios:~]$', prompt + '\r\nunrelated output'):
            with self.subTest(output=output):
                self.assertIsNone(re.search(pattern, output, re.DOTALL))

    def test_bmc_login_prompt_with_kernel_logs(self):
        pattern = spitfire_sm.patterns.bmc_login_prompt
        prompt = 'spitfire-arm login: '
        log = "[52812.440000] integrity: Request for unknown key 'id:42552d07' err -11"
        prefix = 'boot output\r\n'
        for newline in ('\n', '\r\n', '\r\r\n'):
            for separator in ('', newline):
                for suffix in ('', newline):
                    with self.subTest(newline=newline, separator=separator, suffix=suffix):
                        output = prefix + prompt + separator + newline.join([log] * 5) + suffix
                        match = re.search(pattern, output, re.DOTALL)
                        self.assertIsNotNone(match)
                        self.assertEqual(match.group(1), prefix)
        for output in (prompt, prompt + '\r\n', log + '\r\n' + prompt):
            with self.subTest(output=output):
                self.assertIsNotNone(re.search(pattern, output, re.DOTALL))
        for output in (log, 'ios login: ' + log,
                       prompt + 'root\r\nPassword: ' + log,
                       prompt + '\r\nroot@spitfire-arm:~#',
                       prompt + '\r\nunrelated output'):
            with self.subTest(output=output):
                self.assertIsNone(re.search(pattern, output, re.DOTALL))

    def test_switch_accepts_confirmation_and_destination_together(self):
        for timeout, expected_timeout in [(None, 17), (4, 4)]:
            with self.subTest(timeout=timeout):
                original_statements = list(spitfire_sm.login_dialog)
                extra_dialog = Dialog([[r'Continue?', 'sendline(yes)', None, True, False]])
                events = []
                self.spawn.send.side_effect = lambda text: events.append(('send', text))
                def process(dialog, spawn, **kwargs):
                    entries = list(dialog)
                    self.assertEqual(entries[0].pattern, spitfire_sm.patterns.fpga_switch_confirm)
                    self.assertTrue(entries[0].loop_continue)
                    self.assertTrue(entries[0].continue_timer)
                    self.assertIn(list(extra_dialog)[0].pattern,
                                  [statement.pattern for statement in entries])
                    self.assertTrue(all(statement.continue_timer for statement in entries
                                        if statement.loop_continue))
                    terminal = entries[-len(self.sm.states):]
                    self.assertEqual([statement.pattern for statement in terminal],
                                     [state.pattern for state in self.sm.states])
                    self.assertTrue(all(not statement.loop_continue for statement in terminal))
                    spawn.match = Mock(match_output='root@spitfire-arm:~#')
                    self.assertIs(spawn, self.spawn)
                    self.assertEqual(kwargs, {'context': self.context, 'timeout': expected_timeout / 2})

                self.sm.update_cur_state('enable')
                with patch.object(Dialog, 'process', new=process):
                    spitfire_sm.switch_console(self.sm, self.spawn, timeout=timeout,
                                               context=self.context, dialog=extra_dialog)
                self.assertEqual(events, [('send', '\x0f')])
                self.assertEqual(self.sm.current_state, 'bmc')
                self.assertEqual(list(spitfire_sm.login_dialog), original_statements)
                self.assertFalse(list(extra_dialog)[0].continue_timer)

    def test_silent_ctrl_o_falls_back_to_ctrl_w(self):
        with patch.object(Dialog, 'process', side_effect=TimeoutError('confirmation')) as process:
            with self.assertRaises(TimeoutError):
                spitfire_sm.switch_console(self.sm, self.spawn, timeout=4)
            self.assertEqual(process.call_count, 2)
        self.assertEqual(self.spawn.send.call_args_list, [call('\x0f'), call('\x17')])
        self.spawn.sendline.assert_not_called()

    def test_silent_bmc_switch_sends_return_before_fallback(self):
        self.sm.update_cur_state('enable')
        self.spawn.expect.side_effect = TimeoutError('no initial prompt')
        events = []
        self.spawn.send.side_effect = lambda command: events.append(command)
        self.spawn.sendline.side_effect = lambda: events.append('return')

        def process(dialog, spawn, **kwargs):
            self.assertEqual(events, ['\x0f', 'return'])
            spawn.match = Mock(match_output='root@spitfire-arm:~#')

        with patch.object(Dialog, 'process', new=process):
            self.sm.go_to('bmc', self.spawn, timeout=4)
        self.assertEqual(self.sm.current_state, 'bmc')
        self.spawn.send.assert_called_once_with('\x0f')
        self.spawn.sendline.assert_called_once_with()

    def test_console_dialog_round_trip(self):
        script = r'''
import os
import sys
import tty

tty.setraw(sys.stdin.fileno())
mode = sys.argv[1]
aux = False
confirming = False
command = ''

def output(text):
    os.write(sys.stdout.fileno(), text.encode())

def prompt():
    # Separate confirmation and redraw responses so an extra Return cannot be
    # hidden by both prompts arriving in a single PTY read.
    if mode == 'confirmed':
        import time
        time.sleep(0.3)
    output('\r\n[ios:~]$' if aux else '\r\nRP/0/RP0/CPU0:Router#')

output('READY')
while True:
    character = os.read(sys.stdin.fileno(), 1).decode()
    if character in ('\x0f', '\x17'):
        if mode == 'confirmed':
            confirming = True
            output('\r\nFPGA: Switching console to {} port? (y/n)'.format(
                'MAIN' if aux else 'AUX'))
        elif character == '\x0f' and mode in ('ctrl_w', 'silent_ctrl_w'):
            if mode == 'ctrl_w':
                prompt()
        else:
            aux = not aux
            if mode != 'return_prompt':
                prompt()
    elif character in ('\r', '\n'):
        if confirming:
            if command == 'y':
                aux = not aux
                confirming = False
            else:
                output('INVALID CONFIRMATION')
        elif command:
            output('\r\nnot xr_bash' if aux else '\r\nxr_bash')
        command = ''
        prompt()
    else:
        command += character
'''
        for mode in ('confirmed', 'immediate', 'ctrl_w', 'silent_ctrl_w', 'return_prompt'):
            with self.subTest(mode=mode):
                spawn = Spawn('{} -u -c {} {}'.format(
                    shlex.quote(sys.executable), shlex.quote(script), mode))
                try:
                    spawn.expect('READY', timeout=5)
                    self.sm.update_cur_state('enable')
                    with patch.object(spawn, 'send', wraps=spawn.send) as send:
                        self.sm.go_to('aux', spawn, timeout=2)
                        self.assertEqual(self.sm.current_state, 'bmc')
                        self.sm.go_to('enable', spawn, timeout=2)
                        self.assertEqual(self.sm.current_state, 'enable')
                    controls = [entry.args[0] for entry in send.call_args_list
                                if entry.args[0] in ('\x0f', '\x17')]
                    self.assertEqual(controls, ['\x0f', '\x17'] * 2
                                     if mode.endswith('ctrl_w') else ['\x0f'] * 2)
                finally:
                    spawn.close()

    def test_noisy_bmc_discovery_switches_without_prompt_recovery(self):
        script = r'''
import os
import sys
import tty

tty.setraw(sys.stdin.fileno())
log = b"[52812.440000] integrity: Request for unknown key 'id:42552d07' err -11\r\n"
os.write(sys.stdout.fileno(), b'READYroot@spitfire-arm:~# ' + log * 5)
assert os.read(sys.stdin.fileno(), 1) == b'\x0f'
os.write(sys.stdout.fileno(), b'\r\r\n[ios:~]$')
command = ''
while True:
    character = os.read(sys.stdin.fileno(), 1).decode()
    if character in ('\r', '\n'):
        break
    command += character
assert command == sys.argv[1]
os.write(sys.stdout.fileno(), b'\r\nxr_bash\r\n[ios:~]$')
os.read(sys.stdin.fileno(), 1)
'''
        spawn = Spawn('{} -u -c {} {}'.format(
            shlex.quote(sys.executable), shlex.quote(script),
            shlex.quote(self.sm.STATE_GLEAN['xr_bash'][0].command)))
        try:
            spawn.settings = unicon.settings.Settings()
            spawn.expect('READY', timeout=3)
            with patch.object(spawn, 'send', wraps=spawn.send) as send, \
                    patch.object(spawn, 'sendline', wraps=spawn.sendline) as sendline:
                self.sm.go_to('xr_bash', spawn, context=self.context,
                              timeout=4, prompt_recovery=True)
            self.assertEqual(self.sm.current_state, 'xr_bash')
            controls = [entry.args[0] for entry in send.call_args_list
                        if entry.args[0] in ('\x0f', '\x17')]
            self.assertEqual(controls, ['\x0f'])
            sendline.assert_called_once_with(self.sm.STATE_GLEAN['xr_bash'][0].command)
            self.assertNotIn(call('\r'), send.call_args_list)
        finally:
            spawn.close()

    def test_console_timeout_budget_is_not_restarted(self):
        elapsed = [0]
        budgets = []
        probe_budgets = []

        def expect(patterns, **kwargs):
            probe_budgets.append(kwargs['timeout'])
            elapsed[0] += kwargs['timeout']
            raise TimeoutError('no initial prompt')

        def process(dialog, spawn, **kwargs):
            budgets.append(kwargs['timeout'])
            elapsed[0] += kwargs['timeout']
            raise TimeoutError('no console response')

        self.sm.update_cur_state('enable')
        self.spawn.expect.side_effect = expect
        with patch.object(spitfire_sm.time, 'monotonic', side_effect=lambda: elapsed[0]), \
                patch.object(Dialog, 'process', new=process):
            with self.assertRaises(TimeoutError):
                self.sm.go_to('aux', self.spawn, timeout=4)
        self.assertEqual(probe_budgets, [1, 0.5])
        self.assertEqual(budgets, [1, 1.5])
        self.assertEqual(elapsed[0], 4)
        self.assertEqual(self.spawn.send.call_args_list, [call('\x0f'), call('\x17')])
        self.assertEqual(self.spawn.sendline.call_args_list, [call(), call()])

    def test_silent_bmc_login_after_return(self):
        script = r'''
import os
import sys
import tty

tty.setraw(sys.stdin.fileno())

def output(text):
    os.write(sys.stdout.fileno(), text.encode())

def line():
    value = ''
    while True:
        character = os.read(sys.stdin.fileno(), 1).decode()
        if character in ('\r', '\n'):
            return value
        value += character

output('READY')
assert os.read(sys.stdin.fileno(), 1) == b'\x0f'
assert line() == ''
output('\r\nspitfire-arm login: ' + sys.argv[1])
assert line() == 'test-user'
output('\r\nPassword: ')
assert line() == 'test-password'
output('\r\nroot@spitfire-arm:~#')
os.read(sys.stdin.fileno(), 1)
'''
        log = "[52812.440000] integrity: Request for unknown key 'id:42552d07' err -11\r\n"
        for logs in ('', log * 5):
            with self.subTest(noisy=bool(logs)):
                spawn = Spawn('{} -u -c {} {}'.format(
                    shlex.quote(sys.executable), shlex.quote(script), shlex.quote(logs)))
                context = {'credentials': {
                    'bmc': {'username': 'test-user', 'password': 'test-password'}}}
                try:
                    spawn.expect('READY', timeout=3)
                    self.sm.update_cur_state('enable')
                    with patch.object(spawn, 'sendline', wraps=spawn.sendline) as sendline:
                        self.sm.go_to('bmc', spawn, context=context, timeout=4)
                        self.assertEqual(sendline.call_args_list,
                                         [call(), call('test-user'), call('test-password')])
                    self.assertEqual(self.sm.current_state, 'bmc')
                finally:
                    spawn.close()

    def test_detection_and_glean_share_timeout(self):
        elapsed = [0]
        self.spawn.match = Mock(match_output='[ios:~]$')

        def detect(*args, **kwargs):
            elapsed[0] += 3
            self.sm.update_cur_state('bmc')

        with patch.object(spitfire_sm.time, 'monotonic', side_effect=lambda: elapsed[0]), \
                patch.object(spitfire_sm.IOSXRSingleRpStateMachine, 'go_to', side_effect=detect), \
                patch.object(self.sm, 'glean_state') as glean:
            self.sm._detect_state(self.spawn, timeout=4)
        self.assertEqual(glean.call_args.kwargs['timeout'], 1)

    def test_confirmed_switch_uses_remaining_global_deadline(self):
        for confirmation_time in (0, 5):
            with self.subTest(confirmation_time=confirmation_time):
                elapsed = [0]
                confirmed = [False]
                self.spawn.reset_mock()
                self.sm.update_cur_state('enable')

                def process(dialog, spawn, **kwargs):
                    expires = elapsed[0] + kwargs['timeout']
                    self.assertLessEqual(expires, 30)
                    if not confirmed[0] and confirmation_time < expires:
                        elapsed[0] = confirmation_time
                        list(dialog)[0].action(spawn)
                        confirmed[0] = True
                    if expires < 20:
                        elapsed[0] = expires
                        raise TimeoutError('destination not ready')
                    elapsed[0] = 20
                    spawn.match = Mock(match_output='root@spitfire-arm:~#')

                with patch.object(spitfire_sm.time, 'monotonic', side_effect=lambda: elapsed[0]), \
                        patch.object(Dialog, 'process', new=process):
                    self.sm.go_to('aux', self.spawn, timeout=30)
                self.assertEqual(self.sm.current_state, 'bmc')
                self.assertEqual(elapsed[0], 20)
                self.spawn.send.assert_called_once_with('\x0f')
                self.assertEqual(self.spawn.sendline.call_args_list, [call('y')])

    def test_confirmed_timeout_does_not_toggle_again(self):
        elapsed = [0]
        budgets = []

        def process(dialog, spawn, **kwargs):
            if not budgets:
                list(dialog)[0].action(spawn)
            budgets.append(kwargs['timeout'])
            elapsed[0] += kwargs['timeout']
            raise TimeoutError('destination missing')

        self.sm.update_cur_state('enable')
        with patch.object(spitfire_sm.time, 'monotonic', side_effect=lambda: elapsed[0]), \
                patch.object(Dialog, 'process', new=process):
            with self.assertRaises(TimeoutError):
                self.sm.go_to('aux', self.spawn, timeout=4)
        self.assertEqual(budgets, [2, 2])
        self.assertEqual(elapsed[0], 4)
        self.spawn.send.assert_called_once_with('\x0f')
        self.assertEqual(self.spawn.sendline.call_args_list, [call('y')])

class TestIosXrSpitfirePluginDevice(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.md = MockDeviceTcpWrapperSpitfire(port=0, state='spitfire_login')
        cls.md.start()

        cls.testbed = """
        devices:
          Router:
            os: iosxr
            platform: spitfire
            type: router
            tacacs:
                username: admin
            passwords:
                tacacs: lab
                enable: lab
            connections:
              defaults:
                class: unicon.Unicon
              a:
                protocol: telnet
                ip: 127.0.0.1
                port: {}
        """.format(cls.md.ports[0])

    def test_connect(self):
        tb = loader.load(self.testbed)
        self.r = tb.devices.Router
        self.r.connect()
        self.assertEqual(self.r.is_connected(), True)
        self.r.disconnect()

    @classmethod
    def tearDownClass(cls):
        cls.md.stop()


class TestIosXrSpitfirePlugin(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.c = Connection(
            hostname='Router',
            start=['mock_device_cli --os iosxr --state spitfire_login'],
            os='iosxr',
            platform='spitfire',
            credentials={'default': {
                'username': 'admin',
                'password': 'lab'
            }})

    def test_connect(self):
        self.c.connect()
        self.assertEqual(self.c.spawn.match.match_output,
                         'end\r\nRP/0/RP0/CPU0:Router#')

    def test_execute(self):
        r = self.c.execute('show platform')
        with open(
                os.path.join(mockdata_path,
                             'iosxr/spitfire/show_platform.txt'),
                'r') as outputfile:
            expected_device_output = outputfile.read().strip()
        device_output = r.replace('\r', '').strip()
        self.maxDiff = None
        self.assertEqual(device_output, expected_device_output)

    def test_reload(self):
        self.c.reload()

    @classmethod
    def tearDownClass(cls):
        cls.c.disconnect()


class TestIosXrSpitfirePluginPrompts(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.c = Connection(
            hostname='Router',
            start=['mock_device_cli --os iosxr --state spitfire_enable'],
            os='iosxr',
            platform='spitfire',
            mit=True)
        cls.c.connect()

    def test_xr_bash_prompt(self):
        self.c.state_machine.go_to('xr_bash', self.c.spawn)
        self.assertEqual(self.c.spawn.match.match_output,
                         'bash\r\n[ios:/misc/scratch]$')
        self.c.state_machine.go_to('enable', self.c.spawn)
        self.assertEqual(self.c.spawn.match.match_output,
                         'exit\r\nRP/0/RP0/CPU0:Router#')

    def test_xr_run_prompt(self):
        self.c.state_machine.go_to('xr_run', self.c.spawn)
        self.assertEqual(self.c.spawn.match.match_output,
                         'run\r\n[node0_RP0_CPU0:~]$')
        self.c.state_machine.go_to('enable', self.c.spawn)
        self.assertEqual(self.c.spawn.match.match_output,
                         'exit\r\nRP/0/RP0/CPU0:Router#')

    def test_xr_env_prompt(self):
        self.c.state_machine.go_to('xr_env', self.c.spawn)
        self.assertEqual(self.c.spawn.match.match_output,
                         'xrenv\r\nXR[ios:~]$')
        self.c.state_machine.go_to('enable', self.c.spawn)
        self.assertEqual(self.c.spawn.match.match_output,
                         'exit\r\nRP/0/RP0/CPU0:Router#')

    def test_xr_config_prompt(self):
        self.c.state_machine.go_to('config', self.c.spawn)
        self.assertEqual(
            self.c.spawn.match.match_output,
            'configure terminal\r\nRP/0/RP0/CPU0:Router(config)#')
        self.c.state_machine.go_to('enable', self.c.spawn)
        self.assertEqual(self.c.spawn.match.match_output,
                         'end\r\nRP/0/RP0/CPU0:Router#')

    @classmethod
    def tearDownClass(cls):
        cls.c.disconnect()


class TestIosXrSpitfirePluginSvcs(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.c = Connection(
            hostname='Router',
            start=['mock_device_cli --os iosxr --state spitfire_enable'],
            os='iosxr',
            platform='spitfire',
            mit=True)
        cls.c.connect()

    def test_execute(self):
        self.c.enable()
        self.c.execute("bash", allow_state_change=True)
        self.assertEqual(self.c.state_machine.current_state, 'xr_bash')
        with patch.object(spitfire_sm, 'switch_console') as swap:
            self.c.enable()
            self.assertEqual(self.c.state_machine.current_state, 'enable')
            swap.assert_not_called()

    def test_execute_2(self):
        self.c.enable()
        self.c.execute("bash", allow_state_change=True)
        output = self.c.execute("ls", allow_state_change=True)
        self.assertEqual(
            output.strip(),
            'akrhegde_15888571384782863_mppinband_rtr1.log  '
            'akrhegde_15888589016873305_mppinband_rtr1.log  asic-err-logs-backup  clihistory'
        )
        self.assertEqual(self.c.state_machine.current_state, 'xr_bash')

    @classmethod
    def tearDownClass(cls):
        cls.c.disconnect()


class TestIosXrSpitfireHAConnect(unittest.TestCase):

    @classmethod
    def setUp(cls):
        cls.md = MockDeviceTcpWrapperSpitfire(
            port=0, state='spitfire_login,spitfire_console_standby')

        cls.md.start()

        cls.testbed = """
        devices:
          Router:
            os: iosxr
            platform: spitfire
            type: router
            credentials:
              default:
                username: admin
                password: lab
            connections:
              defaults:
                class: unicon.Unicon
              a:
                protocol: telnet
                ip: 127.0.0.1
                port: {}
              b:
                protocol: telnet
                ip: 127.0.0.1
                port: {}

        """.format(cls.md.ports[0], cls.md.ports[1])

        tb = loader.load(cls.testbed)
        cls.r = tb.devices.Router
        cls.r.connect(prompt_recovery=True)

    def test_connect(self):
        self.assertEqual(self.r.is_connected(), True)

    def test_handle(self):
        self.assertEqual(
            self.r.a.role,
            "active",
        )
        self.assertEqual(self.r.b.role, "standby")

    def test_switchto_uses_selected_rp_context(self):
        service = self.r.switchto
        connection = service.get_handle()
        state_machine = connection.state_machine
        original_state = state_machine.current_state
        self.assertIsNot(service.context, connection.context)
        self.assertTrue(connection.context.get('credentials'))
        try:
            for state, transitions in (('enable', 1), ('xr_env', 2)):
                with self.subTest(state=state), \
                        patch.object(state_machine, 'go_to') as go_to, \
                        patch.object(connection, 'sendline'):
                    state_machine.update_cur_state(state)
                    service.call_service('aux', timeout=4)
                    self.assertEqual(go_to.call_count, transitions)
                    for transition in go_to.call_args_list:
                        self.assertIs(transition.kwargs['context'], connection.context)
        finally:
            state_machine.update_cur_state(original_state)

    def test_reload(self):
        self.r.reload()

    def test_switchover(self):
        self.r.switchover(sync_standby=False)

    def test_switchover_with_sync(self):
        self.r.switchover(sync_standby=True)

    @classmethod
    def tearDown(cls):
        cls.r.disconnect()
        cls.md.stop()


class TestIosXrSpitfirePluginConnectReply(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.c = Connection(
            hostname='Router',
            start=['mock_device_cli --os iosxr --state spitfire_enable'],
            os='iosxr',
            platform='spitfire',
            username='admin',
            enable_password='lab',
            connect_reply=Dialog([[r'^(.*?)Password:']]))
        cls.c.connect()

    def test_connection_connectReply(self):
        self.assertIn("^(.*?)Password:",
                      str(self.c.connection_provider.get_connection_dialog()))

    @classmethod
    def tearDownClass(cls):
        cls.c.disconnect()


@patch.object(unicon.plugins.iosxr.spitfire.settings.SpitfireSettings,
              'CONFIG_LOCK_TIMEOUT', 5)
class TestIosXrSpitfirePluginConnectConfigLock(unittest.TestCase):

    def test_config_commit_lock_recovery(self):
        self.md = MockDeviceTcpWrapperSpitfire(
            port=0, state='spitfire_config_commit_lock_enable')
        self.md.start()
        self.r = Connection(
            hostname='Router',
            start=['telnet 127.0.0.1 {}'.format(self.md.ports[0])],
            os='iosxr',
            platform='spitfire',
            credentials={
                'default': {
                    'username': 'admin',
                    'password': 'lab'}},
            log_buffer=True)

        self.r.connect(prompt_recovery=True)

        self.assertTrue(self.r.is_connected)
        self.assertEqual(self.r.state_machine.current_state, 'enable')
        self.assertIn(
            'Configuration changes for commit 1000000003',
            self.r.log_buffer)
        for key in (
                'config_transaction_locked',
                'config_transaction_lock_output',
                'config_transaction_lock_timeout'):
            self.assertNotIn(key, self.r.context)
        self.assertEqual(
            self.r.log_buffer.count(
                'RP/0/RP0/CPU0:Router(config)#logging console disable'),
            2)
        self.assertEqual(
            self.r.log_buffer.count(
                'RP/0/RP0/CPU0:Router(config)#commit'),
            2)
        self.assertEqual(
            self.r.log_buffer.count(
                'RP/0/RP0/CPU0:Router(config)#abort'),
            1)

    def test_configlocktimeout(self):
        self.md = MockDeviceTcpWrapperSpitfire(port=0, state='spitfire_login')
        self.md.start()

        self.testbed = """
        devices:
          Router:
            os: iosxr
            platform: spitfire
            type: router
            tacacs:
                username: admin
            passwords:
                tacacs: lab
                enable: lab
            connections:
              defaults:
                class: unicon.Unicon
              a:
                protocol: telnet
                ip: 127.0.0.1
                port: {}
        """.format(self.md.ports[0])
        tb = loader.load(self.testbed)
        self.r = tb.devices.Router

        try:
            self.r.connect(prompt_recovery=True)
        except Exception:
            connect_fail = True

        self.assertTrue(connect_fail, "Connection failed ")

    def test_configindefinitelock(self):
        self.md = MockDeviceTcpWrapperSpitfire(
            port=0, state='spitfire_enable_config_lock')
        self.md.start()

        self.testbed = """
        devices:
          Router:
            os: iosxr
            platform: spitfire
            type: router
            tacacs:
                username: admin
            passwords:
                tacacs: lab
                enable: lab
            connections:
              defaults:
                class: unicon.Unicon
              a:
                protocol: telnet
                ip: 127.0.0.1
                port: {}
        """.format(self.md.ports[0])
        tb = loader.load(self.testbed)
        self.r = tb.devices.Router

        with patch.object(
                unicon.plugins.iosxr.spitfire.settings.SpitfireSettings,
                'CONFIG_LOCK_TIMEOUT', 0.01), patch(
                    'unicon.plugins.iosxr.spitfire.connection_provider.time.sleep'):
            with self.assertRaisesRegex(
                    Exception, 'Config lock not released even after 10 mins'):
                self.r.connect(prompt_recovery=True)

    def test_configztplock(self):
        self.md = MockDeviceTcpWrapperSpitfire(
            port=0, state='spitfire_enable_ztp_lock')
        self.md.start()

        self.testbed = """
        devices:
          Router:
            os: iosxr
            platform: spitfire
            type: router
            tacacs:
                username: admin
            passwords:
                tacacs: lab
                enable: lab
            connections:
              defaults:
                class: unicon.Unicon
              a:
                protocol: telnet
                ip: 127.0.0.1
                port: {}
        """.format(self.md.ports[0])
        tb = loader.load(self.testbed)
        self.r = tb.devices.Router

        try:
            self.r.connect(prompt_recovery=True)
        except Exception:
            connect_fail = True

        self.assertTrue(connect_fail, "Connection failed ")

    def tearDown(self):
        self.r.disconnect()
        self.md.stop()


class TestIosXrSpitfirePluginSwitchTo(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.c = Connection(
            hostname='Router',
            start=['mock_device_cli --os iosxr --state spitfire_enable'],
            os='iosxr',
            platform='spitfire',
            mit=True)

        cls.c.connect()

    def test_switchto(self):
        self.c.switchto("config")
        self.assertEqual(
            self.c.spawn.match.match_output,
            'configure terminal\r\nRP/0/RP0/CPU0:Router(config)#')
        self.c.switchto('enable')
        self.assertEqual(self.c.spawn.match.match_output,
                         'end\r\nRP/0/RP0/CPU0:Router#')

    def test_switchto_xr_env(self):
        self.c.switchto("xr_run")
        self.assertEqual(self.c.spawn.match.match_output,
                         'run\r\n[node0_RP0_CPU0:~]$')
        self.c.switchto("xr_env")
        self.assertEqual(self.c.spawn.match.match_output,
                         'xrenv\r\nXR[ios:~]$')
        self.c.switchto('enable')
        self.assertEqual(self.c.spawn.match.match_output,
                         'exit\r\nRP/0/RP0/CPU0:Router#')
        self.c.switchto("xr_bash")
        self.assertEqual(self.c.spawn.match.match_output,
                         'bash\r\n[ios:/misc/scratch]$')
        self.c.switchto("xr_env")
        self.assertEqual(self.c.spawn.match.match_output,
                         'xrenv\r\nXR[ios:~]$')
        self.c.switchto('enable')
        self.assertEqual(self.c.spawn.match.match_output,
                         'exit\r\nRP/0/RP0/CPU0:Router#')

    def test_switchto_aux_alias(self):
        with patch.object(self.c.state_machine, 'go_to') as go_to:
            self.c.switchto('aux', timeout=4)
            go_to.assert_called_once()
            self.assertEqual(go_to.call_args.args, ('aux', self.c.spawn))
            self.assertGreater(go_to.call_args.kwargs['timeout'], 0)
            self.assertLessEqual(go_to.call_args.kwargs['timeout'], 4)
            self.assertTrue(go_to.call_args.kwargs['hop_wise'])

    def test_switchto_shares_timeout_after_xr_env(self):
        elapsed = [0]
        budgets = []

        def go_to(target, spawn, **kwargs):
            budgets.append(kwargs['timeout'])
            elapsed[0] += 3 if isinstance(target, list) else kwargs['timeout']
            if isinstance(target, list):
                self.c.state_machine.update_cur_state('xr_bash')
            else:
                raise TimeoutError('destination missing')

        self.c.state_machine.update_cur_state('xr_env')
        try:
            with patch.object(spitfire_services, 'monotonic', side_effect=lambda: elapsed[0]), \
                    patch.object(spitfire_sm.time, 'monotonic', side_effect=lambda: elapsed[0]), \
                    patch.object(self.c, 'sendline'), \
                    patch.object(self.c.state_machine, 'go_to', side_effect=go_to):
                with self.assertRaises(TimeoutError):
                    self.c.switchto.call_service('aux', timeout=4)
            self.assertEqual(budgets, [4, 1])
            self.assertEqual(elapsed[0], 4)
        finally:
            self.c.state_machine.update_cur_state('enable')

    @classmethod
    def tearDownClass(cls):
        cls.c.disconnect()


class TestIosXrSpitfirePluginAttachConsoleService(unittest.TestCase):

    def test_attach_console_rp0(self):
        conn = Connection(
            hostname='Router',
            start=['mock_device_cli --os iosxr --state spitfire_enable'],
            os='iosxr',
            platform='spitfire',
            mit=True)

        conn.connect()
        with conn.attach('0/RP0/CPU0') as console:
            out = console.execute('ls')
            self.assertIn('dummy_file', out)
        ret = conn.spawn.match.match_output
        self.assertIn('exit\r\nlogout\r\nRP/0/RP0/CPU0:Router#', ret)

    def test_attach_console_lc0(self):
        conn = Connection(
            hostname='Router',
            start=['mock_device_cli --os iosxr --state spitfire_enable'],
            os='iosxr',
            platform='spitfire',
            mit=True)

        conn.connect()
        with conn.attach('0/0/CPU0') as console:
            out = console.execute('ls')
            self.assertIn('dummy_file', out)
        ret = conn.spawn.match.match_output
        self.assertIn('exit\r\nlogout\r\nRP/0/RP0/CPU0:Router#', ret)


class TestIosXrSpitfireConfigure(unittest.TestCase):
    """Tests for config prompt handling."""

    @classmethod
    def setUpClass(cls):
        cls._conn = Connection(
            hostname='Router',
            start=[
                'mock_device_cli --os iosxr --platform spitfire --state spitfire_enable'
            ],
            os='iosxr',
            platform='spitfire')

        cls._conn.connect()

    @classmethod
    def tearDownClass(cls):
        cls._conn.disconnect()

    def test_failed_config(self):
        """Check that we can successfully return to an enable prompt after entering failed config."""
        self._conn.execute("configure terminal", allow_state_change=True)
        self._conn.execute("test failed")
        self._conn.spawn.timeout = 60
        self._conn.enable()
    
    def test_learn_hostname(self):
        self.assertEqual('Router', self._conn.hostname)
        self._conn.configure('hostname R2')
        self.assertEqual('R2', self._conn.hostname)

class TestIosXrSpitfireSyslogHandler(unittest.TestCase):
    """Tests for syslog message handling."""

    def test_connect_syslog_messages(self):
        conn = Connection(
            hostname='Router',
            start=[
                'mock_device_cli --os iosxr --platform spitfire --state spitfire_connect_syslog'
            ],
            os='iosxr',
            platform='spitfire')
        conn.connect()

    def test_connect_syslog_messages_show_tech(self):
        conn = Connection(
            hostname='Router',
            start=[
                'mock_device_cli --os iosxr --platform spitfire --state spitfire_showtech_syslog'
            ],
            os='iosxr',
            platform='spitfire',
            mit=True)

        def sendline_wrapper(func, *args, **kwargs):

            def wrapper(*args, **kwargs):
                return func(*args, **kwargs)

            return wrapper

        conn.connect()
        conn.spawn.sendline = Mock(
            side_effect=sendline_wrapper(conn.spawn.sendline))
        conn.execute('show tech')
        conn.spawn.sendline.assert_has_calls(
            [call('show tech'), call(), call()])


if __name__ == "__main__":
    unittest.main()
