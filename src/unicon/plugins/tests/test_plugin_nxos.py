"""
Unittests for NXOS plugin

Uses the unicon.plugins.tests.mock.mock_device_ios script to test NXOS plugin.

"""

__author__ = "Dave Wapstra <dwapstra@cisco.com>"

import os
import re
import yaml
import logging
import unittest
from unittest.mock import Mock, patch

import unicon
from unicon import Connection
from unicon.eal.dialogs import Statement, Dialog
from unicon.core.errors import SubCommandFailure, StateMachineError, \
    ConnectionError
from unicon.plugins.tests.mock.mock_device_nxos import MockDeviceTcpWrapperNXOS
from unicon.plugins.nxos.patterns import NxosPatterns
from unicon.eal.dialogs import Dialog
from unicon.mock.mock_device import mockdata_path
from unicon.plugins.nxos.service_implementation import AttachModuleConsole

with open(os.path.join(mockdata_path, 'nxos/nxos_mock_data.yaml'), 'rb') as datafile:
    mock_data = yaml.safe_load(datafile.read())

unicon.settings.Settings.POST_DISCONNECT_WAIT_SEC = 0
unicon.settings.Settings.GRACEFUL_DISCONNECT_WAIT_SEC = 0.2


class TestNxosConfigPrompt(unittest.TestCase):

    def test_config_prompt_captures_hostname_without_boot_suffix(self):
        match = re.search(NxosPatterns().config_prompt, 'switch(config)#')
        self.assertIsNotNone(match)
        self.assertEqual(match.group('hostname00'), 'switch')

    def test_config_prompt_requires_hostname(self):
        self.assertIsNone(re.search(NxosPatterns().config_prompt, '(config)#'))


class TestNxosPluginConnect(unittest.TestCase):

    def test_login_connect(self):
        c = Connection(hostname='switch',
                       start=['mock_device_cli --os nxos --state exec'],
                       os='nxos',
                       username='cisco',
                       tacacs_password='cisco')
        c.connect()
        assert c.spawn.match.match_output == 'end\r\nswitch# '
        c.disconnect()

    def test_login_kerberos(self):
        c = Connection(hostname='switch',
                       start=['mock_device_cli --os nxos --state username_kerberos'],
                       os='nxos',
                       username='cisco',
                       tacacs_password='cisco')
        c.connect()
        assert c.spawn.match.match_output == 'end\r\nswitch# '
        c.disconnect()

    def test_login_connect_connectReply(self):
        c = Connection(hostname='switch',
                       start=['mock_device_cli --os nxos --state exec'],
                       os='nxos',
                       username='cisco',
                       tacacs_password='cisco',
                       connect_reply=Dialog([[r'^(.*?)Password:']]))
        c.connect()
        self.assertIn("^(.*?)Password:", str(c.connection_provider.get_connection_dialog()))
        c.disconnect()


class TestNxosPluginShellexec(unittest.TestCase):

    def test_shellexec(self):
        c = Connection(hostname='switch',
                       start=['mock_device_cli --os nxos --state exec'],
                       os='nxos',
                       username='cisco',
                       tacacs_password='cisco')

        output = c.shellexec(['sudo yum list installed | grep n9000'])
        assert output == "\r\n".join("""\
sudo yum list installed | grep n9000
base-files.n9000                        3.0.14-r74.2                   installed
bfd.lib32_n9000                         1.0.0-r0                       installed
bash-4.2$""".splitlines())

        assert c.spawn.match.match_output == 'exit\r\nswitch# '
        c.disconnect()


@patch.object(unicon.settings.Settings, 'POST_DISCONNECT_WAIT_SEC', 0)
@patch.object(unicon.settings.Settings, 'GRACEFUL_DISCONNECT_WAIT_SEC', 0.2)
class TestNxosN3KPluginShellexec(unittest.TestCase):

    def test_shellexec_n3k(self):
        c = Connection(hostname='switch',
                       start=['mock_device_cli --os nxos --state exec_n3k'],
                       os='nxos',
                       platform='n3k',
                       username='cisco',
                       tacacs_password='cisco')
        c.shellexec(['ls'])
        assert c.spawn.match.match_output == 'exit\r\nswitch# '
        c.disconnect()


class TestNxosPluginBashService(unittest.TestCase):

    def test_bash(self):
        c = Connection(hostname='switch',
                       start=['mock_device_cli --os nxos --state exec'],
                       os='nxos',
                       username='cisco',
                       tacacs_password='cisco')

        with c.bash_console() as console:
            console.execute('ls')
        self.assertIn('exit', c.spawn.match.match_output)
        self.assertIn('switch#', c.spawn.match.match_output)
        c.disconnect()

    def test_bash_ha(self):
        c = Connection(hostname='switch',
                       start=['mock_device_cli --os nxos --state exec',
                              'mock_device_cli --os nxos --state exec'],
                       os='nxos',
                       username='cisco',
                       tacacs_password='cisco')
        c.connect()
        with c.bash_console() as console:
            console.execute('ls')
        self.assertIn('exit', c.active.spawn.match.match_output)
        self.assertIn('switch#', c.active.spawn.match.match_output)
        c.disconnect()

    def test_bash_ha_standby(self):
        ha = MockDeviceTcpWrapperNXOS(port=0, state='exec,nxos_exec_standby')
        ha.start()
        c = Connection(hostname='switch',
                       start=['telnet 127.0.0.1 ' + str(ha.ports[0]), 'telnet 127.0.0.1 ' + str(ha.ports[1])],
                       os='nxos', username='cisco', tacacs_password='cisco')
        try:
            c.connect()
            with c.bash_console(target='standby') as console:
                console.execute('ls', target='standby')
            self.assertIn('exit', c.standby.spawn.match.match_output)
            self.assertIn('switch(standby)#', c.standby.spawn.match.match_output)
            c.disconnect()
        finally:
            ha.stop()

    def test_bash_module(self):
        c = Connection(hostname='switch',
                       start=['mock_device_cli --os nxos --state exec'],
                       os='nxos',
                       username='cisco',
                       tacacs_password='cisco')

        try:
            c.connect()
            with c.bash_console(module='lc1') as console:
                output = console.execute('ls')
            self.assertEqual(output, 'bootflash                  system                  bin')
            self.assertIn('exit', c.spawn.match.match_output)
            self.assertIn('switch#', c.spawn.match.match_output)
        finally:
            c.disconnect()


class TestNxosPluginGuestshellService(unittest.TestCase):

    def test_guestshell_basic(self):
        c = Connection(hostname='switch',
                       start=['mock_device_cli --os nxos --state exec'],
                       os='nxos',
                       username='cisco',
                       tacacs_password='cisco')

        with c.guestshell() as gs:
            output = gs.execute('pwd')
        self.assertEqual('/home/admin', output)
        self.assertIn('exit', c.spawn.match.match_output)
        self.assertIn('switch#', c.spawn.match.match_output)
        c.disconnect()

    def test_guestshell_enable(self):
        c = Connection(hostname='switch',
                       start=['mock_device_cli --os nxos --state exec'],
                       os='nxos',
                       username='cisco',
                       tacacs_password='cisco')

        with c.guestshell(enable_guestshell=True, retries=5) as gs:
            gs.execute('pwd')
        self.assertIn('exit', c.spawn.match.match_output)
        self.assertIn('switch#', c.spawn.match.match_output)

        # Attempt to activate again - guestshell is already active
        with c.guestshell(enable_guestshell=True, retries=5) as gs:
            gs.execute('pwd')
        c.disconnect()

    def test_guestshell_retries_exceeded_enable(self):
        c = Connection(hostname='switch',
                       start=['mock_device_cli --os nxos --state exec'],
                       os='nxos',
                       username='cisco',
                       tacacs_password='cisco')

        with self.assertRaises(SubCommandFailure) as err:
            with c.guestshell(enable_guestshell=True, retries=2) as gs:
                gs.execute("pwd")
        self.assertEqual("Failed to enable guestshell after 2 tries",
                         str(err.exception))
        c.disconnect()

    def test_guestshell_retries_exceeded_activate(self):
        c = Connection(hostname='switch',
                       start=['mock_device_cli --os nxos --state exec'],
                       os='nxos',
                       username='cisco',
                       tacacs_password='cisco')

        with self.assertRaises(SubCommandFailure) as err:
            with c.guestshell(enable_guestshell=True, retries=3) as gs:
                gs.execute("pwd")
        self.assertEqual("Guestshell failed to become activated after 3 tries",
                         str(err.exception))
        c.disconnect()

    def test_ha_guestshell_basic(self):
        ha = MockDeviceTcpWrapperNXOS(port=0, state='exec,nxos_exec_standby', hostname='switch')
        ha.start()
        d = Connection(hostname='switch',
                       start=['telnet 127.0.0.1 ' + str(ha.ports[0]),
                              'telnet 127.0.0.1 ' + str(ha.ports[1])],
                       os='nxos',
                       username='cisco',
                       tacacs_password='cisco')
        try:
            d.connect()
            with d.guestshell() as gs:
                output = gs.execute('pwd')
            self.assertEqual('/home/admin', output)
            self.assertIn('exit', d.active.spawn.match.match_output)
            self.assertIn('switch#', d.active.spawn.match.match_output)
            d.disconnect()
        finally:
            ha.stop()


class TestNxosPluginAttachConsoleService(unittest.TestCase):

    def test_attach_console_propagates_attach_command_failure(self):
        connection = Mock()
        connection.settings.CONSOLE_TIMEOUT = 1
        connection.expect.side_effect = SubCommandFailure(
            'attach console module is unsupported')

        context = AttachModuleConsole.ContextMgr(connection, module_num=1)

        with self.assertRaises(SubCommandFailure):
            context.__enter__()

        connection.sendline.assert_called_once_with('attach console module 1')
        connection.expect.assert_called_once()

    def test_shell(self):
        c = Connection(hostname='switch',
                       start=['mock_device_cli --os nxos --state exec'],
                       os='nxos',
                       username='cisco',
                       tacacs_password='cisco')

        with c.attach_console(1) as console:
            console.execute('ls')
        self.assertEqual(c.state_machine.current_state, 'enable')
        c.disconnect()


class TestNxosPluginAttachModule(unittest.TestCase):

    def test_attach_module(self):
        c = Connection(hostname='switch',
                       start=['mock_device_cli --os nxos --state exec'],
                       os='nxos',
                       credentials=dict(
                           default=dict(
                               username='cisco',
                               password='cisco')
                       ),
                       init_exec_commands=[],
                       init_config_commands=[]
                       )

        with c.attach(1) as m:
            m.execute('debug platform internal tah elam asic 0', allow_state_change=True)
            m.execute('trigger init asic 0 slice 2 lu-a2d 1 in-select 9 out-select 1 use-src-id 25', allow_state_change=True)
            m.execute('set outer ipv4 dst_ip 225.1.1.1 src_ip 11.2.1.100')
        self.assertEqual(c.state_machine.current_state, 'enable')
        c.disconnect()

    def test_attach_module(self):
        c = Connection(hostname='switch',
                       start=['mock_device_cli --os nxos --state exec'],
                       os='nxos',
                       credentials=dict(
                           default=dict(
                               username='cisco',
                               password='cisco')
                       ),
                       init_exec_commands=[],
                       init_config_commands=[]
                       )

        with c.attach(1) as m:
            m.execute('debug platform internal tah elam asic 0', allow_state_change=True)
            m.execute('trigger init asic 0 slice 2 lu-a2d 1 in-select 9 out-select 1 use-src-id 25', allow_state_change=True)
            m.execute('set outer ipv4 dst_ip 225.1.1.1 src_ip 11.2.1.100')
        self.assertEqual(c.state_machine.current_state, 'enable')
        c.disconnect()


class TestNxosPluginPing6Service(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.d = Connection(hostname='switch',
                           start=['mock_device_cli --os nxos --state exec'],
                           os='nxos',
                           username='cisco',
                           tacacs_password='cisco')
        cls.d.connect()
        cls.ha = MockDeviceTcpWrapperNXOS(port=0, state='exec,nxos_exec_standby')
        cls.ha.start()
        cls.ha_device = Connection(hostname='switch',
                                   start=['telnet 127.0.0.1 ' + str(cls.ha.ports[0]), 'telnet 127.0.0.1 ' + str(cls.ha.ports[1])],
                                   os='nxos', username='cisco', tacacs_password='cisco')
        cls.ha_device.connect()

    @classmethod
    @patch.object(unicon.settings.Settings, 'POST_DISCONNECT_WAIT_SEC', 0)
    @patch.object(unicon.settings.Settings, 'GRACEFUL_DISCONNECT_WAIT_SEC', 0.2)
    def tearDownClass(cls):
        cls.d.disconnect()
        cls.ha_device.disconnect()
        cls.ha.stop()

    def test_ha_ping6(self):
        try:
            self.ha_device.ping6(addr="2003::7010", vrf="management")
            result = True
        except Exception as e:
            print('Error in ping6 service for dual rp: {}'.format(e))
            result = False
        self.assertTrue(result)

    def test_single_rp_ping6(self):
        try:
            self.d.ping6(addr="2003::7010", vrf="management")
            result = True
        except Exception as e:
            print('Error in ping6 service for single rp: {}'.format(e))
            result = False
        self.assertTrue(result)


class TestNxosPluginExecute(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = Connection(hostname='switch',
                           start=['mock_device_cli --os nxos --state exec'],
                           os='nxos',
                           username='cisco',
                           tacacs_password='cisco',
                           init_exec_commands=[],
                           init_config_commands=[])
        cls.c.connect()

    @classmethod
    def tearDownClass(cls):
        cls.c.disconnect()

    def test_execute_show_feature(self):
        cmd = 'show feature'
        expected_response = mock_data['exec']['commands'][cmd].strip()
        r = self.c.execute(cmd).replace('\r', '')
        self.assertEqual(r, expected_response)

    def test_execute_error_pattern(self):
        for cmd in ['not a real command', 'system mode maintenance | command failed']:
          with self.assertRaises(SubCommandFailure):
              self.c.execute(cmd)

    def test_execute_error_pattern_negative(self):
        self.c.execute('not a real command partial')

    def test_execute_copy_not_allowed(self):
        with self.assertRaises(SubCommandFailure):
            self.c.execute('copy sftp://server/root/nxos.7.0.3.I7.8.bin bootflash:///nxos.7.0.3.I7.8.bin vrf management')

        with self.assertRaises(SubCommandFailure):
            self.c.execute('copy scp://localhost/nxos.7.0.3.I7.8.bin bootflash:///nxos.7.0.3.I7.8.bin vrf management')

    def test_module_reload(self):
        self.c.execute('reload module 1')

    def test_show_logging(self):
        self.maxDiff = None
        cmd = 'show logging logfile'
        output = self.c.execute(cmd).replace('\r', '')
        expected_response = mock_data['exec']['commands'][cmd].strip()
        self.assertEqual(output, expected_response)


class TestNxosCrash(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.c = Connection(hostname='switch',
                           start=['mock_device_cli --os nxos --state exec'],
                           os='nxos',
                           username='cisco',
                           tacacs_password='cisco',
                           init_exec_commands=[],
                           init_config_commands=[])
        cls.c.connect()

    @classmethod
    @patch.object(unicon.settings.Settings, 'POST_DISCONNECT_WAIT_SEC', 0)
    @patch.object(unicon.settings.Settings, 'GRACEFUL_DISCONNECT_WAIT_SEC', 0.2)
    def tearDownClass(cls):
        cls.c.execute('boot', allow_state_change=True)
        cls.c.disconnect()

    def test_execute_crash(self):
        self.c.enable()
        with self.assertRaises(StateMachineError):
            self.c.execute('crash command')
        self.assertEqual(self.c.state_machine.current_state, 'rommon')


class TestNxosPluginReloadService(unittest.TestCase):

    def test_reload_config_lock_retries_succeed_with_default(self):
        dev = Connection(
            hostname='N93_1',
            start=['mock_device_cli --os nxos --state login2 --hostname N93_1'],
            os='nxos',
            username='cisco',
            tacacs_password='cisco',
            enable_password='cisco',
        )
        dev.connect()
        dev.start = ['mock_device_cli --os nxos --state reconnect_login --hostname N93_1']
        dev.settings.RELOAD_RECONNECT_WAIT = 1
        dev.settings.CONFIG_LOCK_RETRY_SLEEP = 1
        dev.reload()
        dev.configure('no logging console')
        dev.disconnect()

    def test_reload_config_lock_retries_succeed(self):
        dev = Connection(
            hostname='N93_1',
            start=['mock_device_cli --os nxos --state login2 --hostname N93_1'],
            os='nxos',
            username='cisco',
            tacacs_password='cisco',
            enable_password='cisco',
        )
        dev.connect()
        dev.settings.RELOAD_RECONNECT_WAIT = 1
        dev.settings.CONFIG_LOCK_RETRY_SLEEP = 1
        dev.start = ['mock_device_cli --os nxos --state reconnect_login --hostname N93_1']
        dev.reload(config_lock_retries=2, config_lock_retry_sleep=1)
        dev.configure('no logging console')
        dev.disconnect()

    def test_reload_config_lock_retries_fail(self):
        dev = Connection(
            hostname='N93_1',
            start=['mock_device_cli --os nxos --state login2 --hostname N93_1'],
            os='nxos',
            username='cisco',
            tacacs_password='cisco',
            enable_password='cisco',
        )
        dev.connect()
        dev.settings.RELOAD_RECONNECT_WAIT = 1
        dev.settings.CONFIG_LOCK_RETRY_SLEEP = 1
        dev.settings.CONFIG_LOCK_RETRIES = 1
        dev.start = ['mock_device_cli --os nxos --state reconnect_login --hostname N93_1']
        with self.assertRaises(SubCommandFailure):
            dev.reload(config_lock_retries=1, config_lock_retry_sleep=1)

    def test_reload_skip_poap(self):
        dev = Connection(
            hostname='N93_1',
            start=['mock_device_cli --os nxos --state login2 --hostname N93_1'],
            os='nxos',
            username='cisco',
            tacacs_password='cisco',
            enable_password='cisco',
        )
        dev.connect()
        dev.settings.RELOAD_RECONNECT_WAIT = 1
        dev.reload(reload_command='reload skip_poap')
        dev.configure('no logging console')
        dev.disconnect()

    def test_reload_skip_poap2(self):
        dev = Connection(
            hostname='N93_1',
            start=['mock_device_cli --os nxos --state exec2 --hostname N93_1'],
            os='nxos',
            username='cisco',
            tacacs_password='cisco',
            enable_password='cisco',
        )
        dev.connect()
        dev.settings.RELOAD_RECONNECT_WAIT = 1
        dev.reload(reload_command='reload skip_poap2')
        dev.reload(reload_command='reload skip_poap2')
        dev.configure('no logging console')
        dev.disconnect()

    def test_reload_sleep_succeed(self):
        dev = Connection(
            hostname='N93_1',
            start=['mock_device_cli --os nxos --state login2 --hostname N93_1'],
            os='nxos',
            username='cisco',
            tacacs_password='cisco',
            enable_password='cisco',
        )
        dev.connect()
        dev.settings.POST_RELOAD_WAIT = 1
        reconnect_sleep_value = 0.05
        with self.assertLogs(dev.log, logging.DEBUG) as cm:
            dev.reload(reload_command='reload buffer settle', 
                       reconnect_sleep=reconnect_sleep_value)
            self.assertIn(
                f'INFO:{dev.log.name}:Waiting for boot messages to settle for '
                f'{reconnect_sleep_value} seconds', 
                cm.output)
            self.assertNotIn(
                f'INFO:{dev.log.name}:Waiting for boot messages to settle for '
                f'{dev.settings.POST_RELOAD_WAIT} seconds', 
                cm.output)

    def test_reload_sleep_timeout(self):
        dev = Connection(
            hostname='N93_1',
            start=['mock_device_cli --os nxos --state login2 --hostname N93_1'],
            os='nxos',
            username='cisco',
            tacacs_password='cisco',
            enable_password='cisco',
        )
        dev.connect()
        with self.assertLogs(dev.log, logging.DEBUG) as cm:
            dev.reload(reload_command='reload buffer settle', 
                       reconnect_sleep=1.5, 
                       timeout=1)
            self.assertIn(
                f'INFO:{dev.log.name}:Time out, trying to acces device..', 
                cm.output)

    def test_reload_with_error_pattern(self):
        c = Connection(
             hostname='N93_1',
             start=['mock_device_cli --os nxos --state login2 --hostname N93_1'],
             os='nxos',
             username='cisco',
             tacacs_password='cisco',
             enable_password='cisco',
         )
        install_add_one_shot_dialog = Dialog([
                  Statement(pattern=r".*reload of the system\. "
                                    r"Do you want to proceed\? \[y\/n\]",
                            action='sendline(y)',
                            loop_continue=True,
                            continue_timer=False),

                  Statement(pattern=r"FAILED:.* ",
                            action=None,
                            loop_continue=False,
                            continue_timer=False),
          ])
        error_pattern=[r"FAILED:.* ",]

        try:
            c.connect()
            c.settings.POST_RELOAD_WAIT = 1
            with self.assertRaises(SubCommandFailure):
                c.reload('active_install_add',
                          reply=install_add_one_shot_dialog,
                          error_pattern = error_pattern)

            self.assertEqual(c.state_machine.current_state, 'enable')
        finally:
             c.disconnect()

    def test_reload_ha_with_error_pattern(self):
        md = MockDeviceTcpWrapperNXOS(port=0, state='exec,nxos_exec_standby')
        md.start()
        c = Connection(hostname='switch',
                        start=['telnet 127.0.0.1 ' + str(md.ports[0]),
                               'telnet 127.0.0.1 ' + str(md.ports[1])],
                        os='nxos', username='cisco', tacacs_password='cisco')
        install_add_one_shot_dialog = Dialog([
                  Statement(pattern=r"FAILED:.* ",
                            action=None,
                            loop_continue=False,
                            continue_timer=False),
          ])
        error_pattern=[r"FAILED:.* ",]

        try:
            c.connect()
            c.settings.POST_RELOAD_WAIT = 1
            with self.assertRaises(SubCommandFailure):
                c.reload('active_install_add',
                          reply=install_add_one_shot_dialog,
                          error_pattern = error_pattern)
        finally:
            c.disconnect()
            md.stop()

class TestNxosPluginMaintenanceMode(unittest.TestCase):

    def test_maint_mode(self):
        dev = Connection(
            hostname='N93_1',
            start=['mock_device_cli --os nxos --state exec_maint --hostname N93_1'],
            os='nxos',
            credentials={
                'defaut': {
                    'username': 'cisco',
                    'password': 'cisco'
                }
            }
        )
        dev.connect()
        dev.disconnect()


class TestNxosPluginDebugMode(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.dev = Connection(
            hostname='N93_1',
            start=['mock_device_cli --os nxos --state exec --hostname N93_1'],
            os='nxos',
            credentials={
                'defaut': {
                    'username': 'cisco',
                    'password': 'cisco'
                }
            }
        )
        cls.dev.connect()

    @classmethod
    def tearDownClass(cls):
        cls.dev.disconnect()

    def test_debug_prompt(self):
        self.dev.execute('load dplug', allow_state_change=True)
        self.dev.enable()

    def test_debug_sqlite(self):
        self.dev.execute('load dplug', allow_state_change=True)
        self.dev.execute('sqlite3 test.db', allow_state_change=True)
        self.dev.enable()


class TestNxosIncorrectLogin(unittest.TestCase):

    def test_incorrect_login(self):
        dev = Connection(
            hostname='switch',
            start=['mock_device_cli --os nxos --state password4'],
            os='nxos',
            credentials={
                'default': {
                    'username': 'admin',
                    'password': 'cisco'
                }
            }
        )
        dev.connect()
        dev.disconnect()


class TestNxosPluginConfigure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dev = Connection(hostname='switch',
                             start=['mock_device_cli --os nxos --state exec'],
                             os='nxos',
                             username='cisco',
                             tacacs_password='cisco',
                             init_exec_commands=[],
                             init_config_commands=[])
        cls.dev.connect()

    def test_execute_configure_commit(self):
        acl_cfg = "configure session acl6\nip access-list acl6\n"\
            "10 permit ip 63.1.1.1/24 64.1.1.1/24\nip access-list acl5\n10 permit ip 130.1.1.1/24 140.1.1.1/24"

        out = self.dev.configure(acl_cfg, commit=True)
        self.assertIn('Commit Successful', out)

    def test_configure_error_pattern(self):
        for cmd in ['b', 'boot']:
          with self.assertRaises(SubCommandFailure):
              self.dev.configure(cmd)
        self.dev.disconnect()

    def test_config_locked(self):
        c = Connection(hostname='RouterRP',
                       start=['mock_device_cli --os nxos --state exec'],
                       os='nxos',
                       mit=True,
                       init_exec_commands=[],
                       init_config_commands=[],
                       settings=dict(POST_DISCONNECT_WAIT_SEC=0,GRACEFUL_DISCONNECT_WAIT_SEC=0.2),
                       log_buffer=True
                       )
        c.connect()

        c.execute('set config lock count 2')
        c.settings.CONFIG_LOCK_RETRIES = 0
        c.settings.CONFIG_LOCK_RETRY_SLEEP = 0

        with self.assertRaises(StateMachineError):
            c.configure('')

        c.execute('set config lock count 2')
        with self.assertRaises(StateMachineError):
            c.configure('', lock_retries=1, lock_retry_sleep=1)

        c.execute('set config lock count 3')
        c.settings.CONFIG_LOCK_RETRIES = 1
        c.settings.CONFIG_LOCK_RETRY_SLEEP = 1
        with self.assertRaises(StateMachineError):
            c.configure('')

        c.execute('set config lock count 3')
        c.settings.CONFIG_LOCK_RETRIES = 5
        c.settings.CONFIG_LOCK_RETRY_SLEEP = 1
        c.configure('')

        c.disconnect()
        
    def test_configure_update_hostname(self):
        self.dev.configure('switchname Router')

class TestNxosConfigureDual(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dev = Connection(hostname='switch',
                             start=['mock_device_cli --os nxos --state exec'],
                             os='nxos',
                             username='cisco',
                             tacacs_password='cisco',
                             init_exec_commands=[],
                             init_config_commands=[])
        cls.dev.connect()

    def test_configure_dual(self):
        out = self.dev.configure_dual(['feature isis'])
        self.assertIn('Verification Succeeded.', out)

        # test on normal configure
        config = self.dev.configure('no logging console')
        self.assertIn('no logging console', config)

    def test_configure_dual_mode(self):
        out = self.dev.configure(['feature isis'], mode='dual')
        self.assertIn('Verification Succeeded.', out)
        # test on normal configure
        config = self.dev.configure('no logging console')
        self.assertIn('no logging console', config)

    def test_configure_dual_mode_attribute(self):
        self.dev.configure.mode = 'dual'
        out = self.dev.configure(['feature isis'])
        self.assertIn('Verification Succeeded.', out)
        self.dev.configure.mode = 'default'

        # test on normal configure
        config = self.dev.configure('no logging console')
        self.assertIn('no logging console', config)

    def test_connect_config_dual(self):
        dev = Connection(hostname='switch',
                         start=['mock_device_cli --os nxos --state config_dual_commit'],
                         os='nxos',
                         username='cisco',
                         tacacs_password='cisco',
                         init_exec_commands=[],
                         init_config_commands=[]
                         )
        dev.connect()
        self.assertEqual(dev.state_machine.current_state, 'enable')

    @classmethod
    def tearDownClass(cls):
        cls.dev.disconnect()


class TestNxosPluginSwitchtoVdc(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.c = Connection(hostname='N77',
                           start=['mock_device_cli --os nxos --state exec --hostname N77'],
                           os='nxos',
                           credentials=dict(default=dict(username='cisco', password='cisco')),
                           log_buffer=True)
        cls.c.connect()

    @classmethod
    def tearDownClass(cls):
        cls.c.disconnect()

    def test_switchto_vdc_switchback(self):
        self.c.switchto('N77_3')
        self.c.switchback()

    def test_switchto_new_vdc_switchback(self):
        self.c.switchto('N77_4')
        self.c.switchback()


class TestNxosL2ribPyClient(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.dev = Connection(hostname='switch',
                             start=['mock_device_cli --os nxos --state exec'],
                             os='nxos',
                             username='cisco',
                             tacacs_password='cisco',
                             init_exec_commands=[],
                             init_config_commands=[],
                             log_buffer=True)
        cls.dev.connect()

    def test_001_l2rib_pycl_cmd_no_arg(self):
        self.dev.execute('run bash sudo su', allow_state_change=True)
        self.dev.execute('/isan/bin/l2rib_pycl', allow_state_change=True)
        self.dev.execute('help')
        self.dev.enable()

    def test_002_l2rib_pycl_cxt_mgr_no_arg(self):
        with self.dev.l2rib_pycl() as l2rib_pycl:
            l2rib_pycl.execute('help')

    def test_003_l2rib_pycl_service_no_arg(self):
        self.dev.l2rib_pycl()
        self.dev.execute('help')
        self.dev.execute('exit', allow_state_change=True)
        self.dev.enable()

    def test_004_l2rib_pycl_cmd_random(self):
        self.dev.execute('run bash sudo su', allow_state_change=True)
        self.dev.execute('/isan/bin/l2rib_pycl -r', allow_state_change=True)
        self.dev.execute('help')
        self.dev.enable()

    def test_005_l2rib_pycl_cxt_mgr_random(self):
        with self.dev.l2rib_pycl(client_id="-r") as l2rib_pycl:
            l2rib_pycl.execute('help')

    def test_006_l2rib_pycl_service_random(self):
        self.dev.l2rib_pycl(client_id="-r")
        self.dev.execute('help')
        self.dev.execute('exit', allow_state_change=True)
        self.dev.enable()

    def test_007_l2rib_pycl_cmd_client_id(self):
        self.dev.execute('run bash sudo su', allow_state_change=True)
        self.dev.execute('/isan/bin/l2rib_pycl 1000', allow_state_change=True)
        self.dev.execute('help')
        self.dev.enable()

    def test_008_l2rib_pycl_ctx_mgr_client_id(self):
        with self.dev.l2rib_pycl(client_id=1000) as l2rib_pycl:
            l2rib_pycl.execute('help')

    def test_009_l2rib_pycl_service_client_id(self):
        self.dev.l2rib_pycl(client_id=1000)
        self.dev.execute('help')
        self.dev.execute('exit', allow_state_change=True)
        self.dev.enable()

    def test_010_l2rib_pycl_cmd_client_name(self):
        self.dev.execute('run bash sudo su', allow_state_change=True)
        self.dev.execute('/isan/bin/l2rib_pycl CONSUMER', allow_state_change=True)
        self.dev.execute('help')
        self.dev.enable()

    def test_011_l2rib_pycl_ctx_mgr_client_name(self):
        with self.dev.l2rib_pycl(client_id='CONSUMER') as l2rib_pycl:
            l2rib_pycl.execute('help')

    def test_012_l2rib_pycl_service_client_name(self):
        self.dev.l2rib_pycl(client_id='CONSUMER')
        self.dev.execute('help')
        self.dev.execute('exit', allow_state_change=True)
        self.dev.enable()

    def test_013_l2rib_pycl_ctx_mgr_execute(self):
        self.dev.l2rib_pycl().execute('help')
        self.dev.enable()

    def test_014_l2rib_pycl_prompt_delay_default(self):
        with self.dev.l2rib_pycl(client_id='PROMPT_DELAY_DEFAULT') as l2rib_pycl:
            l2rib_pycl.execute('help')

    def test_015_l2rib_pycl_prompt_delay_custom(self):
        with self.dev.l2rib_pycl(
            client_id='PROMPT_DELAY_CUSTOM',
            timeout=75) as l2rib_pycl:
            l2rib_pycl.execute('help')

    @classmethod
    def tearDownClass(cls):
        cls.dev.disconnect()


class TestNxosL2ribDtClient(unittest.TestCase):
    '''
    This is a replica class of TestNxosL2ribPyClient.
    It has been created to test now deprecated serive "l2rib_dt"
    This class should be removed once the service is removed from the codebase.
    Also, related mock data entries also should be removed from the nxos_mock_data.yaml file.
    '''

    @classmethod
    def setUpClass(cls):
        cls.dev = Connection(hostname='switch',
                             start=['mock_device_cli --os nxos --state exec'],
                             os='nxos',
                             username='cisco',
                             tacacs_password='cisco',
                             init_exec_commands=[],
                             init_config_commands=[],
                             log_buffer=True)
        cls.dev.connect()

    def test_001_l2rib_dt_cmd_no_arg(self):
        self.dev.execute('run bash sudo su', allow_state_change=True)
        self.dev.execute('/isan/bin/l2rib_dt', allow_state_change=True)
        self.dev.execute('help')
        self.dev.enable()

    def test_002_l2rib_dt_cxt_mgr_no_arg(self):
        with self.dev.l2rib_dt() as l2rib_dt:
            l2rib_dt.execute('help')

    def test_003_l2rib_dt_service_no_arg(self):
        self.dev.l2rib_dt()
        self.dev.execute('help')
        self.dev.execute('exit', allow_state_change=True)
        self.dev.enable()

    def test_004_l2rib_dt_cmd_random(self):
        self.dev.execute('run bash sudo su', allow_state_change=True)
        self.dev.execute('/isan/bin/l2rib_dt -r', allow_state_change=True)
        self.dev.execute('help')
        self.dev.enable()

    def test_005_l2rib_dt_cxt_mgr_random(self):
        with self.dev.l2rib_dt(client_id="-r") as l2rib_dt:
            l2rib_dt.execute('help')

    def test_006_l2rib_dt_service_random(self):
        self.dev.l2rib_dt(client_id="-r")
        self.dev.execute('help')
        self.dev.execute('exit', allow_state_change=True)
        self.dev.enable()

    def test_007_l2rib_dt_cmd_client_id(self):
        self.dev.execute('run bash sudo su', allow_state_change=True)
        self.dev.execute('/isan/bin/l2rib_dt 1000', allow_state_change=True)
        self.dev.execute('help')
        self.dev.enable()

    def test_008_l2rib_dt_ctx_mgr_client_id(self):
        with self.dev.l2rib_dt(client_id=1000) as l2rib_dt:
            l2rib_dt.execute('help')

    def test_009_l2rib_dt_service_client_id(self):
        self.dev.l2rib_dt(client_id=1000)
        self.dev.execute('help')
        self.dev.execute('exit', allow_state_change=True)
        self.dev.enable()

    def test_010_l2rib_dt_cmd_client_name(self):
        self.dev.execute('run bash sudo su', allow_state_change=True)
        self.dev.execute('/isan/bin/l2rib_dt CONSUMER', allow_state_change=True)
        self.dev.execute('help')
        self.dev.enable()

    def test_011_l2rib_dt_ctx_mgr_client_name(self):
        with self.dev.l2rib_dt(client_id='CONSUMER') as l2rib_dt:
            l2rib_dt.execute('help')

    def test_012_l2rib_dt_service_client_name(self):
        self.dev.l2rib_dt(client_id='CONSUMER')
        self.dev.execute('help')
        self.dev.execute('exit', allow_state_change=True)
        self.dev.enable()

    def test_013_l2rib_dt_ctx_mgr_execute(self):
        self.dev.l2rib_dt().execute('help')
        self.dev.enable()

    def test_014_l2rib_dt_prompt_delay_default(self):
        with self.dev.l2rib_dt(client_id='PROMPT_DELAY_DEFAULT') as l2rib_dt:
            l2rib_dt.execute('help')

    def test_015_l2rib_dt_prompt_delay_custom(self):
        with self.dev.l2rib_dt(
            client_id='PROMPT_DELAY_CUSTOM',
            timeout=75) as l2rib_dt:
            l2rib_dt.execute('help')

    @classmethod
    def tearDownClass(cls):
        cls.dev.disconnect()


class TestNxosRommonBoot(unittest.TestCase):

    def test_loader_init(self):
        dev = Connection(hostname='switch',
                         start=['mock_device_cli --os nxos --state loader'],
                         os='nxos',
                         username='cisco',
                         tacacs_password='cisco',
                         init_exec_commands=[],
                         init_config_commands=[],
                         log_buffer=True,
                         settings={'BOOT_TIMEOUT': 10},
                         mit=True)
        try:
            dev.connect()
            self.assertEqual(dev.state_machine.current_state, 'rommon')
        finally:
            dev.disconnect()

    def test_loader_state(self):
        dev = Connection(hostname='switch',
                         start=['mock_device_cli --os nxos --state loader'],
                         os='nxos',
                         username='cisco',
                         tacacs_password='cisco',
                         init_exec_commands=[],
                         init_config_commands=[],
                         settings={'BOOT_TIMEOUT': 10},
                         log_buffer=True)
        try:
            dev.connect()
            self.assertEqual(dev.state_machine.current_state, 'enable')
        finally:
            dev.disconnect()

    def test_loader_init_commands(self):
        dev = Connection(hostname='switch',
                         start=['mock_device_cli --os nxos --state loader'],
                         os='nxos',
                         username='cisco',
                         tacacs_password='cisco',
                         init_exec_commands=[],
                         init_config_commands=[],
                         log_buffer=True,
                         settings={
                            'ROMMON_INIT_COMMANDS': ['recoverymode=1'],
                            'BOOT_TIMEOUT': 10}
                         )
        try:
            output = dev.connect()
            assert 'recoverymode' in output
            self.assertEqual(dev.state_machine.current_state, 'enable')
        finally:
            dev.disconnect()

    def test_loader_boot_image_from_loader(self):
        dev = Connection(hostname='switch',
                         start=['mock_device_cli --os nxos --state loader'],
                         os='nxos',
                         username='cisco',
                         tacacs_password='cisco',
                         init_exec_commands=[],
                         init_config_commands=[],
                         log_buffer=True,
                         settings={'BOOT_TIMEOUT': 10},
                         image_to_boot='test.bin'
                         )
        try:
            dev.connect()
            self.assertEqual(dev.state_machine.current_state, 'enable')
        finally:
            dev.disconnect()

    def test_loader_boot_image_from_boot(self):
        dev = Connection(hostname='switch',
                         start=['mock_device_cli --os nxos --state boot'],
                         os='nxos',
                         username='cisco',
                         tacacs_password='cisco',
                         init_exec_commands=[],
                         init_config_commands=[],
                         log_buffer=True,
                         settings={'BOOT_TIMEOUT': 10},
                         image_to_boot='test.bin'
                         )
        try:
            dev.connect()
            self.assertEqual(dev.state_machine.current_state, 'enable')
        finally:
            dev.disconnect()

    def test_loader_boot_image_via_boot(self):
        dev = Connection(hostname='switch',
                         start=['mock_device_cli --os nxos --state loader'],
                         os='nxos',
                         username='cisco',
                         tacacs_password='cisco',
                         init_exec_commands=[],
                         init_config_commands=[],
                         log_buffer=True,
                         settings={'BOOT_TIMEOUT': 10},
                         image_to_boot='new.bin'
                         )
        try:
            dev.connect()
            self.assertEqual(dev.state_machine.current_state, 'enable')
        finally:
            dev.disconnect()

    def test_loader_boot_image_via_boot_with_config_init_cmds(self):
        dev = Connection(hostname='switch',
                         start=['mock_device_cli --os nxos --state loader'],
                         os='nxos',
                         username='cisco',
                         tacacs_password='cisco',
                         init_exec_commands=[],
                         init_config_commands=[],
                         log_buffer=True,
                         image_to_boot='new.bin',
                         settings={
                            'BOOT_INIT_CONFIG_COMMANDS': ['admin-password secret'],
                            'BOOT_TIMEOUT': 10}
                         )
        try:
            dev.connect()
            self.assertEqual(dev.state_machine.current_state, 'enable')
        finally:
            dev.disconnect()

    def test_connect_in_boot(self):
        dev = Connection(hostname='switch',
                         start=['mock_device_cli --os nxos --state boot'],
                         os='nxos',
                         username='cisco',
                         tacacs_password='cisco',
                         init_exec_commands=[],
                         init_config_commands=[],
                         log_buffer=True,
                         image_to_boot='new.bin',
                         settings={
                            'BOOT_INIT_CONFIG_COMMANDS': ['admin-password secret'],
                            'BOOT_TIMEOUT': 10}
                         )
        try:
            output = dev.connect()
            assert 'admin-password secret' in output
            self.assertEqual(dev.state_machine.current_state, 'enable')
        finally:
            dev.disconnect()

    def test_connect_in_boot_config(self):
        dev = Connection(hostname='switch',
                         start=['mock_device_cli --os nxos --state boot_config'],
                         os='nxos',
                         username='cisco',
                         tacacs_password='cisco',
                         init_exec_commands=[],
                         init_config_commands=[],
                         log_buffer=True,
                         image_to_boot='new.bin',
                         settings={
                            'BOOT_INIT_CONFIG_COMMANDS': ['admin-password secret'],
                            'BOOT_TIMEOUT': 10}
                         )
        try:
            output = dev.connect()
            assert 'admin-password secret' in output
            self.assertEqual(dev.state_machine.current_state, 'enable')
        finally:
            dev.disconnect()

    def test_configure_in_boot(self):
        dev = Connection(hostname='switch',
                         start=['mock_device_cli --os nxos --state boot'],
                         os='nxos',
                         username='cisco',
                         tacacs_password='cisco',
                         init_exec_commands=[],
                         init_config_commands=[],
                         log_buffer=True,
                         settings={'BOOT_TIMEOUT': 10},
                         mit=True
                         )
        try:
            dev.connect()
            dev.configure('admin-password secret')
        finally:
            dev.disconnect()

if __name__ == "__main__":
    unittest.main()
