"""
Module:
    unicon.plugins.generic

Authors:
    pyATS TEAM (pyats-support@cisco.com, pyats-support-ext@cisco.com)

Description:
    Module for defining all the Patterns required for the
    generic implementation
"""
from unicon.patterns import UniconCorePatterns

class GenericPatterns(UniconCorePatterns):

    """
        Class defines all the patterns required
        for generic
    """

    def __init__(self):

        """ initialises all generic patterns
        """
        super().__init__()
        # self.enable_prompt = r'.*%N#\s?$'
        self.default_hostname_pattern = r'(?:WLC|RouterRP|[Rr]outer|[Ss]witch|Controller|ios)[\w-]*'

        self.enable_prompt = r'^(.*?)(Router|Router-stby|Router-sdby|RouterRP|RouterRP-standby|%N-standby|%N\(standby\)|%N-sdby|%N-stby|(S|s)witch|(S|s)witch\(standby\)|Controller|ios|-Slot[0-9]+|%N)(\(boot\))*#\s?$'

        # self.disable_prompt = r'.*%N>\s?$'
        self.disable_prompt = r'^(.*?)(Router|Router-stby|Router-sdby|RouterRP|RouterRP-standby|%N-standby|%N-sdby|%N-stby|(S|s)witch|s(S|s)witch\(standby\)|Controller|ios|-Slot[0-9]+|%N)(\(boot\))*>\s?$'

        # self.config_prompt = r'.*%N\(config.*\)#\s?$'
        self.config_prompt = r'^(.*)\(.*(con|cfg|ipsec-profile|ca-trustpoint|gkm-local-server)\S*\)#\s?$'
        self.rommon_prompt = r'^(.*?)(rommon[\s\d]*>|switch:|grub>)\s*(\x1b\S+)?$'
        # self.standby_enable_prompt = r'^(.*?)(RouterRP-standby|%N-standby|%N-sdby|%N\(standby\))#\s?$'
        # self.standby_disable_prompt = r'^(.*?)(RouterRP-standby|%N-standby|%N-sdby|%N\(standby\))>\s?$'
        self.standby_locked = r'^.*?([S|s]tandby console disabled|This \(D\)RP Node is not ready or active for login \/configuration.*)'
        self.shell_prompt = r'^(.*)%N\(shell\)>\s?'

        self.disconnect_message = r'Received disconnect from .*:'
        self.password_ok = r'Password OK\s*$'

        self.continue_connect = r'Are you sure you want to continue connecting \(yes/no(/\[fingerprint\])?\)'

        self.cisco_commit_changes_prompt = r'Uncommitted changes found, commit them\? \[yes/no/CANCEL\]'
        self.juniper_commit_changes_prompt = r'Discard changes and continue\? \[yes,no\]'

        self.hit_enter = r'Hit Enter to proceed:'
        self.press_ctrlx = r"^(.*?)Press Ctrl\+x to Exit the session"
        self.connected = r'^(.*?)Connected.'

        self.enter_basic_mgmt_setup = r'Would you like to enter basic management setup\? \[yes/no\]:\s*$'
        self.kerberos_no_realm = r'^(.*)Kerberos:\s*No default realm defined for Kerberos!\s*$'

        self.passphrase_prompt = r'^.*Enter passphrase for key .*?:\s*?'

        # Keep the legacy loose match for prompt markers attached to the prompt
        # text. When a space precedes '$' or '#', require a prompt-shaped body
        # so arbitrary output such as a generated config line ending in '$'
        # does not end OS learning early. Horizontal whitespace is intentional:
        # a newline must not act as the separator before a prompt marker.
        self.learn_os_prompt = (
            r'^(?:'
            r'(?:[\w.@:/()+~-]+|\[[^\]\r\n]+\])[ \t]+\$|'
            r'(?:[\w.@:/()+~-]+(?:[ \t]+~)?|\[[^\]\r\n]+\])[ \t]+#|'
            r'.*?(?<!config)(?<!conf)(?:[>~%]|(?<!\s)\$|[^#\s]#|~ #|~/|^admin:|^#)'
            r')\s?(\x1b\S+)?$'
        )

        self.sudo_password_prompt = r'^.*(\[sudo\] password for .*?:|This is your UNIX password:)\s*$'

        # *Sep 6 23:13:38.188: %PNP-6-PNP_SDWAN_STARTED: PnP SDWAN started (7) via (pnp-sdwan-abort-on-cli) by (pid=3, pname=Exec)
        # *Sep 6 23:18:11.702: %ENVIRONMENTAL-1-ALERT: Temp: Inlet 1, Location: R0, State: Warning, Reading: 45 Celsius
        # *Sep 6 17:43:41.291: %Cisco-SDWAN-RP_0-CFGMGR-4-WARN-300005: New admin password not set yet, waiting for daemons to read initial config.
        # Guestshell destroyed successfully
        # %Error opening tftp://255.255.255.255/network-confg (Timed out)
        # %Error opening tftp://255.255.255.255/cisconet.cfg (Timed out)
        # %Error opening tftp://255.255.255.255/switch-confg (Timed out)
        # LC/0/2/CPU0:Sep 10 00:54:42.841
        # RP/0/0/CPU0:Oct  9 01:44:47.875
        # *May 28 09:01:05.136: yang-infra: Default hostkey created (NETCONF_SSH_RSA_KEY.server)
        # *May 28 09:01:11.975: PKI_SSL_IPC: SUDI certificate chain and key pair are invalid
        # SECURITY WARNING - Module: SSH, Command: crypto key generate rsa ..., Reason: SSH RSA host key uses insufficient key length, Remediation: Configure SSH RSA host key with minimum key length of 3072 bits
        # Switch#[OK]
        # % WARNING: The master key is not configured, so passwords/secrets might not be encrypted.
        # Configure the master key by using the following command: "key config-key password-encrypt <encryption-key>
        # Applying config on Switch 3...[DONE]
        # UNIX ERR:tcgetattr:Inappropriate ioctl for device
        self.pnp_http_timeout_pattern = (
            r"PnP HTTP timed out(?: \(\d+/\d+\))? on connection to "
            r"PnP server \(\S+\)"
        )
        self.syslog_message_pattern = (
            r"^.*?(%\w+(-\S+)?-\d+-\w+|"
            r"yang-infra:|PKI_SSL_IPC:|Guestshell destroyed successfully|"
            r"^" + self.pnp_http_timeout_pattern + r"|"
            r"%Error opening tftp:\/\/255\.255\.255\.255|Autoinstall trying|"
            r"audit: kauditd hold queue overflow|SECURITY WARNING|%RSA key|INSECURE DYNAMIC WARNING|"
            r"key config-key password-encrypt|"
            r"Applying config on Switch\s+\d+|"
            r"Failed to generate persistent self-signed certificate\.|"
            r"Secure server will use temporary self-signed certificate\.|"
            r"(LC|RP)/\d+/\d+/CPU\d+:\w+\s+\d+\s+\d{2}:\d{2}:\d{2}|"
            r"\[OK\]|"
            r"UNIX ERR:tcgetattr:Inappropriate ioctl for device"
            r").*\s*$"
        )
        self.system_shell_consent_prompt = (
            r"Are you sure you want to continue\?[ \t]*\[y/n\][ \t]*"
        )
        self.config_locked = r'Configuration (mode )?(is )?locked|Config mode cannot be entered'

        self.config_start = r'Enter configuration commands, one per line\.\s+End with CNTL/Z\.\s*$'

        self.enable_secret = r'^.*?(Enter|Confirm) enable secret( \[<Use current secret>\])?:\s*$'
        self.enable_password = r'^.*?enable[\r\n]*.*?[Pp]assword( for )?(\S+)?: ?$'

        # The optional ``\r?\n[\s\S]*`` tail forces whole-buffer (multi-line) match
        # mode so the selection prompt is still matched when any log message
        # (autoinstall, syslog, etc.) is printed on the line right after the
        # prompt. Kept generic to tolerate future/unknown trailing output.
        self.enter_your_selection_2 = r'^.*?Enter your selection( \[2])?:[ \t]*(\r?\n[\s\S]*)?$'

        self.guestshell_prompt = r'^(.*)\[\S+@guestshell\s+.*\][#\$]\s?$'

        self.press_any_key = r'^.*?Press any key to continue\..*?$'

        # VT100 patterns
        self.get_cursor_position = r'\x1b\[6n'

        self.new_password = r'^(Enter new password|Confirm password):\s*$'

        self.enter_your_encryption_selection_2 = r'^.*?Enter your encryption selection( \[2])?:\s*$'

        self.no_password_set = r'^.*% (No password set|Error in authentication.).*'

        self.tclsh_continue = r'^\+\>\s?$'
