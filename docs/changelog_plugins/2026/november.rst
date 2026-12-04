November 2026
=============

November 24 - Unicon.Plugins v26.11
-----------------------------------



.. csv-table:: Module Versions
    :header: "Modules", "Versions"

        ``unicon.plugins``, v26.11
        ``unicon``, v26.11




Changelogs
^^^^^^^^^^

--------------------------------------------------------------------------------
                                      Fix                                       
--------------------------------------------------------------------------------

* iosxe/cat9k/c9350 stack
    * Complete reload dialog processing when a member returns to a disable prompt, avoiding a threading timeout after boot.

* iosxe/stack
    * Updated the stack discovery pattern to also match the "All chassis in the stack have been discovered" message.
    * Updated the ROMMON prompt pattern to recognize rommon 1 > prompt on C9500 StackWise Virtual device

* ios-xe asr1k
    * Recover a standby console session closed during an HA reload and retry transient reconnect failures within the config sync wait period.

* generic
    * Updated context manager base service behavior
        * Use the requested target handle when creating context manager services
        * Expose callable service helpers from context manager objects while preserving connection and device fallback for non-service attributes
    * Preserve pending IOS XE system-shell consent by stripping syslog output sharing or following the prompt before the caller answers it.
    * Recheck consent after syslog settling before sending a return.
    * Add mixed-line, chunked, trailing-syslog and settling regressions while retaining ordinary syslog recovery and existing execute dialog ordering.
    * Updated configure service prompt handling
        * Use configure matched prompt retry settings for service dialogs
        * Refresh the current state from the last matched prompt before returning configure sessions to the end state

* iosxr/spitfire
    * Added the ``aux`` console target as an alias for the internal ``bmc`` state.
    * Disambiguated AUX and XR bash prompts during connection and service state detection, and preserved list-target prompt detection.
    * Supported confirmed and immediate Ctrl-O console switching while retaining Ctrl-W fallback and detecting the restored console state.
    * Shared the requested timeout across console switching, state detection, and the remaining target-state transition.
    * Sent only the confirmation line when accepting console switching, avoiding an extra prompt redraw before state disambiguation.

* iosxe
    * Reset the HA configure service to normal configuration mode after ACM rules commands so stack console initialization after reload succeeds.

* iosxe/iosxr/nxos
    * Updated prompt patterns used during boot, config, and admin state detection
