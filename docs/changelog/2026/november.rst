November 2026
=============

November 24 - Unicon v26.11
---------------------------



.. csv-table:: Module Versions
    :header: "Modules", "Versions"

        ``unicon.plugins``, v26.11
        ``unicon``, v26.11




Changelogs
^^^^^^^^^^

unicon
""""""
--------------------------------------------------------------------------------
                                      New                                       
--------------------------------------------------------------------------------

* unicon.sshutils
    * Added runtime SSH tunnel targets and ownership-aware leases, with a public release API for tunnels created by the caller.
    * Prevented old leases from removing replacement tunnels after a release or proxy reconnect.
    * Allowed stale tunnels to be recreated for a changed runtime target and added optional idempotent release of an already absent owned forwarding.
    * Retained lease completion across proxy reconnection and replacement tunnel cleanup without removing another consumer's forwarding.
    * Kept restoration retryable when a stale tunnel listener is recreated within the same proxy session, including failed recreation attempts.

* unicon.logs
    * Added LogRedactionFilter
        * Redact configured literal strings and regular expression matches from log records, including streamed output and exception text, while the filter is scoped to the requested logger.

--------------------------------------------------------------------------------
                                      Fix                                       
--------------------------------------------------------------------------------

* mock
    * Preserved queued input when continuing a hotkey interaction, including transitions between hotkey menus. Ordinary command reads, leaving hotkey mode, and terminal restoration retain input-flushing semantics.

* unicon.bases.routers.connection
    * Fixed SingleRP connection teardown when no connection provider has been initialized. Disconnecting an instantiated but never-connected connection now returns without raising ``AttributeError``.

* unicon.bases.routers.connection_provider
    * Modified BaseCommonRpConnectionProvider
        * Fixed an issue where logout timed out when the device was in configuration mode.

* unicon.settings
    * Modified Settings
        * Handle missing or inaccessible passwd entries when resolving the default Linux username, and log a warning when using the fallback.

* unicon.sshutils
    * Modified SSHTunnel
        * Validate a tunnel is still live before reusing it, instead of trusting a cached flag. Fixes stale tunnels causing "Connection refused" after the proxy reconnects.

* unicon.utils
    * Modified Utils
        * Strip OSC sequences terminated by ST or BEL when cleaning terminal output.

unicon.plugins
""""""""""""""
--------------------------------------------------------------------------------
                                      Fix                                       
--------------------------------------------------------------------------------

* generic plugin
    * Modified Copy
        * Detect copy error and retry messages in the dialog output and include the reported device error in the resulting failure message.

* linux plugin
    * Modified LinuxPatterns
        * Lines starting with '%%' (MOTD/banner boxes such as '%%% text %%%') are no longer matched as the shell prompt by the default prompt and learn_hostname patterns. Previously the connection could finish on the banner before login completed, shifting every later command output.
