"""Exercise shell consent through execute with asynchronous console input."""

import re
import unittest
from collections import deque
from unittest.mock import MagicMock

from unicon import Connection
from unicon.eal.backend.spawn import RawSpawn
from unicon.eal.dialogs import Dialog, Statement
from unicon.plugins.generic.statements import (
    generic_statements, syslog_stripper, syslog_wait_send_return)


REQUEST = 'request platform software system shell'
CONSENT = 'Are you sure you want to continue? [y/n] '
SYSLOG = ('*Nov 20 2026 19:11:29.824: %PKI-6-TRUSTPOINT_CREATE: '
          'Trustpoint: SLA-TrustPoint created successfully')


class ShellConsentSpawn(RawSpawn):
    """A console transport using the real buffer matcher and dialog processor."""

    def __init__(self, connection, chunks):
        super().__init__('shell-consent-test', settings=connection.settings,
                         logger=connection.log)
        self.buffer = 'Router#'
        self.chunks = deque()
        self.consent_chunks = chunks
        self.state = 'enable'
        self.sent = []

    def is_readable(self, timeout=0.01):
        return bool(self.chunks)

    def is_writable(self, timeout=0.01):
        return True

    def _read(self, size):
        return self.chunks.popleft().encode()

    def _send(self, command):
        if not command:
            return True
        self.sent.append((self.state, command))
        if command == REQUEST + '\r':
            self.state = 'consent'
            self.chunks.extend(self.consent_chunks)
        elif command == 'y\r' and self.state == 'consent':
            self.state = 'shell'
            self.chunks.append('y\r\nShell access was granted\r\n[Router_RP_0:/]$ ')
        elif command in ('\r', 'n\r') and self.state == 'consent':
            self.state = 'enable'
            self.chunks.append('\r\nAborted.  System shell access not granted\r\nRouter#')
        elif command == 'y\r':
            self.chunks.append(
                'y\r\n% Bad IP address or host name'
                '% Unknown command or computer name, or unable to find computer address'
                '\r\nRouter#')
        elif command == 'echo shell-marker\r':
            self.chunks.append('echo shell-marker\r\nshell-marker\r\n[Router_RP_0:/]$ ')
        elif command == 'exit\r':
            self.state = 'enable'
            self.chunks.append('exit\r\nRouter#')
        elif command == 'show clock\r':
            self.chunks.append('show clock\r\n12:00:00 UTC\r\n' + SYSLOG)
        else:
            self.chunks.append('\r\nRouter#')
        return True

    def close(self):
        self.chunks.clear()


class TestIosXEShellConsent(unittest.TestCase):

    def connect(self, chunks):
        connection = Connection(
            hostname='Router', os='iosxe', start=['shell-consent-test'],
            log_stdout=False, log_buffer=True,
            settings={'SYSLOG_WAIT': 0.01, 'POST_DISCONNECT_WAIT_SEC': 0,
                      'EXECUTE_STATE_CHANGE_MATCH_RETRY_SLEEP': 0},
        )
        connection.state_machine.update_cur_state('enable')
        connection.spawn = ShellConsentSpawn(connection, chunks)
        connection.spawn.match_buffer([
            connection.state_machine.get_state('enable').pattern,
        ])
        connection.spawn.trim_buffer()
        self.addCleanup(connection.spawn.close)
        return connection

    def enter_shell(self, chunks):
        connection = self.connect(chunks)
        default_patterns = connection.execute.dialog.get_pattern_list()
        reply = Dialog([Statement(
            pattern=r'.*\?\s\[y\/n\].*', action='sendline(y)',
            loop_continue=True, continue_timer=False,
        )])
        output = connection.execute(
            REQUEST, reply=reply, allow_state_change=True, timeout=2,
        )
        self.assertIn('Shell access was granted', output)
        self.assertEqual(connection.state_machine.current_state, 'shell')
        self.assertEqual(connection.spawn.sent, [
            ('enable', REQUEST + '\r'), ('consent', 'y\r'),
        ])
        self.assertEqual(connection.execute('echo shell-marker'), 'shell-marker')
        connection.execute('exit', allow_state_change=True)
        self.assertEqual(connection.state_machine.current_state, 'enable')
        self.assertEqual(connection.execute.dialog.get_pattern_list(), default_patterns)
        self.assertEqual(len(reply.statements), 1)

    def test_mixed_syslog_and_consent(self):
        self.enter_shell([SYSLOG + CONSENT])

    def test_chunked_syslog_and_consent(self):
        self.enter_shell([SYSLOG, '', 'Are you sure you want to ', '',
                          'continue? [y/', '', 'n] '])

    def test_consent_followed_by_syslog(self):
        self.enter_shell([CONSENT + '\r\n' + SYSLOG])

    def test_consent_followed_by_multiple_syslogs(self):
        self.enter_shell([SYSLOG + CONSENT + '\r\n\r\n' + SYSLOG +
                          '\r\n' + SYSLOG + '\r\n'])

    def test_pnp_syslog_and_chunked_consent(self):
        self.enter_shell([
            'PnP HTTP timed out on connection to PnP server (192.0.2.1)\r\n',
            'Are you sure you want to ', '', 'continue? [y/', '', 'n] ',
        ])

    def test_clean_consent(self):
        self.enter_shell([CONSENT])

    def test_mixed_consent_honors_negative_reply(self):
        connection = self.connect([SYSLOG + CONSENT])
        reply = Dialog([Statement(
            pattern=r'.*\?\s\[y/n\].*', action='sendline(n)',
            loop_continue=True, continue_timer=False,
        )])
        output = connection.execute(REQUEST, reply=reply, timeout=2)
        self.assertIn('Aborted.  System shell access not granted', output)
        self.assertEqual(connection.state_machine.current_state, 'enable')
        self.assertEqual(connection.spawn.sent, [
            ('enable', REQUEST + '\r'), ('consent', 'n\r'),
        ])

    def test_ordinary_syslog_recovers_prompt(self):
        connection = self.connect([])
        default_patterns = connection.execute.dialog.get_pattern_list()
        output = connection.execute('show clock', timeout=2)
        self.assertIn('12:00:00 UTC', output)
        self.assertEqual(connection.spawn.sent, [
            ('enable', 'show clock\r'), ('enable', '\r'),
        ])
        self.assertEqual(connection.state_machine.current_state, 'enable')
        self.assertEqual(
            connection.execute._last_dialog.get_pattern_list()[:len(default_patterns)],
            default_patterns,
        )

    def test_default_confirmation_precedes_reply(self):
        connection = self.connect(['Proceed? [confirm] [y/n] '])
        reply = Dialog([Statement(
            pattern=r'.*\[y/n\].*', action='sendline(n)',
            loop_continue=True, continue_timer=False,
        )])
        output = connection.execute(
            REQUEST, reply=reply, allow_state_change=True, timeout=2,
        )
        self.assertIn('Shell access was granted', output)
        self.assertEqual(connection.spawn.sent, [
            ('enable', REQUEST + '\r'), ('consent', 'y\r'),
        ])

    def test_platform_statement_precedes_reply(self):
        connection = self.connect([SYSLOG + CONSENT])
        connection.execute.dialog.append(Statement(
            pattern=r'.*Are you sure you want to continue\? \[y/n\].*',
            action='sendline(y)',
            loop_continue=True, continue_timer=False,
        ))
        reply = Dialog([Statement(
            pattern=r'.*\[y/n\].*', action='sendline(n)',
            loop_continue=True, continue_timer=False,
        )])
        output = connection.execute(
            REQUEST, reply=reply, allow_state_change=True, timeout=2,
        )
        self.assertIn('Shell access was granted', output)
        self.assertEqual(connection.spawn.sent, [
            ('enable', REQUEST + '\r'), ('consent', 'y\r'),
        ])

    def test_explicit_service_dialog_still_overrides_defaults(self):
        connection = self.connect(['Proceed? [confirm] [y/n] '])
        reply = Dialog([Statement(
            pattern=r'.*\[y/n\].*', action='sendline(n)',
            loop_continue=True, continue_timer=False,
        )])
        output = connection.execute(
            REQUEST, reply=reply, service_dialog=Dialog([]), timeout=2,
        )
        self.assertIn('Aborted.  System shell access not granted', output)
        self.assertEqual(connection.spawn.sent, [
            ('enable', REQUEST + '\r'), ('consent', 'n\r'),
        ])


class TestShellConsentSyslogRecovery(unittest.TestCase):

    def recover_syslog(self, buffer):
        spawn = MagicMock()
        spawn.buffer = buffer
        spawn.match.match_output = buffer
        spawn.settings.SYSLOG_WAIT = 0
        spawn.settings.SYSLOG_SETTLE_TIMEOUT = 0.02
        syslog_wait_send_return(spawn, {'buffer_len': len(buffer)})
        return spawn

    def assert_consent_preserved(self, spawn):
        spawn.sendline.assert_not_called()
        self.assertIn(CONSENT, spawn.buffer)
        last_line = spawn.buffer.rstrip().splitlines()[-1]
        self.assertIsNone(re.match(generic_statements.syslog_msg_stmt.pattern, last_line))

    def test_pending_consent_excludes_syslog_recovery(self):
        for newline in ('\r\n', '\n', '\r'):
            for buffer in (
                SYSLOG + CONSENT,
                SYSLOG + CONSENT + newline + SYSLOG,
                CONSENT + newline + SYSLOG + newline + SYSLOG + newline,
            ):
                with self.subTest(buffer=buffer):
                    self.assert_consent_preserved(self.recover_syslog(buffer))

    def test_ordinary_syslog_and_answered_consent_allow_recovery(self):
        for newline in ('\r\n', '\n', '\r'):
            for buffer in (
                SYSLOG,
                'Router#' + newline + SYSLOG + newline,
                CONSENT + 'y' + newline + SYSLOG,
                CONSENT + newline + 'Shell access was granted' + newline + SYSLOG,
                'Quoted prompt: "' + CONSENT + '"' + newline + SYSLOG,
            ):
                with self.subTest(buffer=buffer):
                    spawn = self.recover_syslog(buffer)
                    spawn.sendline.assert_called_once()
                    self.assertEqual(spawn.buffer, buffer)

    def test_syslog_before_device_prompt_does_not_trigger_recovery(self):
        for prompt in ('Router#', '[Router_RP_0:/]$ ', 'ordinary output'):
            with self.subTest(prompt=prompt):
                spawn = self.recover_syslog(SYSLOG + '\r\n' + prompt)
                spawn.sendline.assert_not_called()

    def test_large_multiline_output_before_device_prompt(self):
        buffer = (SYSLOG + '\r\n') * 100 + 'Router#'
        self.recover_syslog(buffer).sendline.assert_not_called()

    def test_consent_preserves_preceding_command_output(self):
        prefix = REQUEST + '\r\nActivity within this shell can jeopardize the system.\r\n'
        spawn = self.recover_syslog(prefix + SYSLOG + CONSENT + '\r\n' + SYSLOG)
        self.assert_consent_preserved(spawn)
        self.assertEqual(spawn.buffer, prefix + CONSENT)

    def test_latest_consent_is_preserved_after_an_answered_prompt(self):
        prefix = CONSENT + 'y\r\nShell access was granted\r\n'
        spawn = self.recover_syslog(prefix + SYSLOG + CONSENT)
        self.assert_consent_preserved(spawn)
        self.assertEqual(spawn.buffer, prefix + CONSENT)

    def test_consent_arriving_during_settle_does_not_send_return(self):
        for message in (
            SYSLOG,
            'PnP HTTP timed out on connection to PnP server (192.0.2.1)',
        ):
            with self.subTest(message=message):
                spawn = MagicMock()
                spawn.buffer = message
                spawn.match.match_output = message
                spawn.settings.SYSLOG_WAIT = 0.001
                spawn.settings.SYSLOG_SETTLE_TIMEOUT = 0.02
                session = {'buffer_len': len(message)}

                def read_update_buffer():
                    if CONSENT not in spawn.buffer:
                        spawn.buffer += '\r\n' + CONSENT + '\r\n' + SYSLOG

                spawn.read_update_buffer.side_effect = read_update_buffer
                syslog_wait_send_return(spawn, session)
                syslog_wait_send_return(spawn, session)
                self.assert_consent_preserved(spawn)

    def test_syslog_stripping_still_preserves_command_output(self):
        spawn = MagicMock()
        spawn.buffer = '12:00:00 UTC\r\n' + SYSLOG + '\r\nRouter#'
        syslog_stripper(spawn)
        self.assertEqual(spawn.buffer, '12:00:00 UTC\r\n\nRouter#')

    def test_device_prompt_arriving_during_pnp_settle_needs_no_return(self):
        spawn = MagicMock()
        message = 'PnP HTTP timed out on connection to PnP server (192.0.2.1)'
        spawn.buffer = message
        spawn.match.match_output = message
        spawn.settings.SYSLOG_WAIT = 0.001
        spawn.settings.SYSLOG_SETTLE_TIMEOUT = 0.02

        def read_update_buffer():
            if not spawn.buffer.endswith('Router#'):
                spawn.buffer += '\r\nRouter#'

        spawn.read_update_buffer.side_effect = read_update_buffer
        syslog_wait_send_return(spawn, {})
        spawn.sendline.assert_not_called()
