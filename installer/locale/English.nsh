!define LANG "ENGLISH" ; Must be the lang name define by NSIS

!insertmacro LANG_STRING INSTALLER_LANGUAGE_TITLE "The installer language"
!insertmacro LANG_STRING INSTALL_LANGUAGE_MESSAGE "Please select the installer language"

!insertmacro LANG_STRING PRODUCT_NAME "WIME Input Methods"

!insertmacro LANG_STRING MB_REBOOT_REQUIRED "WIME has been uninstalled, but some files are still in use and will be removed at the next restart.$\r$\nDo you want to restart now? (Select $\"No$\" to restart later yourself)"
!insertmacro LANG_STRING PRODUCT_PAGE "WIME project home page"
!insertmacro LANG_STRING PRODUCT_PUBLISHER "WIME development team"
!insertmacro LANG_VERSION_KEY ProductName "WIME Input Methods"
!insertmacro LANG_VERSION_KEY CompanyName "WIME development team"
!insertmacro LANG_VERSION_KEY FileDescription "WIME Input Methods Setup"
!insertmacro LANG_STRING FINISH_TEXT "$(PRODUCT_NAME) has been installed.$\r$\n$\r$\nPress Win+Space to switch to an input method marked $\"(WIME)$\", such as $\"大易輸入法 (WIME)$\" (Dayi).$\r$\n$\r$\nIf none is listed, add the Chinese (Traditional, Taiwan) language, or add the keyboard in that language's options, under Settings > Time && language > Language (Language && region on Windows 11).$\r$\n$\r$\nThe settings tools of the input methods are in the $\"${START_MENU_FOLDER}$\" folder of the Start menu.$\r$\n$\r$\nWhen updating: programs that are already open use the new version after they are restarted (or after signing out and in)."

!insertmacro LANG_STRING LICENSE_TOP "WIME is free software. This is the full text of its license, the LGPL 2.1, for your information."
!insertmacro LANG_STRING LICENSE_BOTTOM "You do not have to accept this license to use WIME; it applies when you modify or distribute it. Click Next to continue."
!insertmacro LANG_STRING LICENSE_NEXT "&Next >"
!insertmacro LANG_STRING AtLeastWin10_MESSAGE "Sorry, this program requires Windows 10 or later"
!insertmacro LANG_STRING REBOOT_QUESTION "The installation was not completed: a file is in use and could not be deleted or overwritten.$\r$\n$\r$\nIf the old version was already removed, the WIME input methods cannot be used until WIME is installed again. Please restart the computer and run the installer again. Your settings and learned words are kept.$\r$\n$\r$\nDo you want to restart now? (Select $\"No$\" to restart later yourself)"
!insertmacro LANG_STRING INST_FAILED_MESSAGE "The installation was not completed. A file may be in use, which prevents it from being deleted or overwritten.$\r$\n$\r$\nIf the old version was already removed, the WIME input methods cannot be used until WIME is installed again. Please restart the computer and run the installer again. Your settings and learned words are kept."
!insertmacro LANG_STRING PENDING_DELETE_MESSAGE "A previous uninstall or upgrade scheduled WIME files for deletion at the next reboot. Installing now would have the newly installed files deleted at that reboot.$\r$\nPlease reboot first, then run the installer again."
!insertmacro LANG_STRING UNINSTALL_OLD "WIME $R1 is installed on this computer. Do you want to install ${PRODUCT_VERSION} in its place?$\r$\n$\r$\nYour settings and learned words are kept. Nothing changes if you cancel before clicking Install.$\r$\n$\r$\nSelecting $\"No$\" closes the installer."
!insertmacro LANG_STRING REMOVING_OLD_VERSION "Removing the old version..."

!insertmacro LANG_STRING SECTION_MAIN "WIME main program (required)"
!insertmacro LANG_STRING IME_SECTION_GROUP "Input methods"

!insertmacro LANG_STRING CHEWING "Chewing"
!insertmacro LANG_STRING CHECJ "Cangjie"
!insertmacro LANG_STRING CHEDAYI "Dayi"
!insertmacro LANG_STRING CHEPHONETIC "Phonetic (look up Dayi codes)"


!insertmacro LANG_STRING SecMain_DESC "The program all input methods share. Always installed."
!insertmacro LANG_STRING IME_SECTION_GROUP_DESC "Choose the input methods to install: Chewing, Cangjie, Dayi and Phonetic."
!insertmacro LANG_STRING chewing_DESC "Type in bopomofo; characters are chosen from the context."
!insertmacro LANG_STRING checj_DESC "Type with Cangjie codes. Several Cangjie tables are included."
!insertmacro LANG_STRING chedayi_DESC "Type with Dayi codes. The 3-code and 4-code tables are included."
!insertmacro LANG_STRING chephonetic_DESC "Find a character by bopomofo and see its Dayi code. For everyday bopomofo typing choose Chewing."

!insertmacro LANG_STRING SET_CHEWING "Setup Chewing input method"
!insertmacro LANG_STRING SET_CHEWING_PHRASES "Edit Chewing phrases"

!insertmacro LANG_STRING SET_CHECJ "Setup Cangjie input method"
!insertmacro LANG_STRING SET_CHEDAYI "Setup Dayi input method"
!insertmacro LANG_STRING SET_CHEPHONETIC "Setup Phonetic input method"

!insertmacro LANG_STRING UNINSTALL_PIME "Uninstall WIME"
!insertmacro LANG_STRING REPORT_ISSUE "Report a problem"
!insertmacro LANG_STRING UNINSTALL_KEEPS_DATA "Your settings and learned words are kept, and a new installation uses them again. To remove them too, press Win+R after uninstalling, enter %APPDATA%\PIME and delete the folder that opens."