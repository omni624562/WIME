!define LANG "ENGLISH" ; Must be the lang name define by NSIS

!insertmacro LANG_STRING INSTALLER_LANGUAGE_TITLE "The installer language"
!insertmacro LANG_STRING INSTALL_LANGUAGE_MESSAGE "Please select the installer language"

!insertmacro LANG_STRING PRODUCT_NAME "WIME Input Methods"

!insertmacro LANG_STRING INST_TYPE_STD "Standard installation"
!insertmacro LANG_STRING INST_TYPE_FULL "Full installation"
!insertmacro LANG_STRING MB_REBOOT_REQUIRED "A reboot is required to complete the uninstallation。$\r$\nDo you want to reboot now? (Select $\"No$\" if you want to reboot at a later time)"
!insertmacro LANG_STRING PRODUCT_PAGE "WIME project home page"
!insertmacro LANG_STRING PRODUCT_PUBLISHER "WIME development team"
!insertmacro LANG_VERSION_KEY ProductName "WIME Input Methods"
!insertmacro LANG_VERSION_KEY CompanyName "WIME development team"
!insertmacro LANG_VERSION_KEY FileDescription "WIME Input Methods Setup"
!insertmacro LANG_STRING FINISH_TEXT "$(PRODUCT_NAME) has been installed.$\r$\n$\r$\nPress Win+Space to switch to an input method marked $\"(WIME)$\", such as $\"大易輸入法 (WIME)$\" (Dayi).$\r$\n$\r$\nIf none is listed, add the Chinese (Traditional, Taiwan) language, or add the keyboard in that language's options, under Settings > Time && language > Language (Language && region on Windows 11).$\r$\n$\r$\nThe settings tools of the input methods are in the $\"${START_MENU_FOLDER}$\" folder of the Start menu.$\r$\n$\r$\nWhen updating: programs that are already open use the new version after they are restarted (or after signing out and in)."

!insertmacro LANG_STRING AtLeastWin10_MESSAGE "Sorry, this program requires Windows 10 or later"
!insertmacro LANG_STRING REBOOT_QUESTION "The installation failed and could no be completed.$\r$\nA file may be in use, that prevents it from being deleted or overwritten.$\n$\nIt is recommended that you reboot the system and run the installer again.$\r$\nDo you want to reboot now? (Select $\"No$\" if you want to reboot at a later time)"
!insertmacro LANG_STRING INST_FAILED_MESSAGE "The installation failed and could no be completed.$\n$\rA file may be in use, that prevents it from being deleted or overwritten.$\n$\nIt is recommended that you reboot the system and run the installer again."
!insertmacro LANG_STRING PENDING_DELETE_MESSAGE "A previous uninstall or upgrade scheduled WIME files for deletion at the next reboot. Installing now would have the newly installed files deleted at that reboot.$\r$\nPlease reboot first, then run the installer again."
!insertmacro LANG_STRING UNINSTALL_OLD "An older version of WIME has been detected. Do you want to remove the old version and continue installing the new version?$\r$\n$\r$\nThe old version is removed only when you click Install; cancelling before that keeps it."
!insertmacro LANG_STRING REMOVING_OLD_VERSION "Removing the old version..."

!insertmacro LANG_STRING SECTION_MAIN "WIME input method platform"
!insertmacro LANG_STRING IME_SECTION_GROUP "Input method modules"
!insertmacro LANG_STRING PYTHON_CHT_SECTION_GROUP "Traditional Chinese"

!insertmacro LANG_STRING CHEWING "Chewing"
!insertmacro LANG_STRING CHECJ "Cangjie"
!insertmacro LANG_STRING CHEDAYI "Dayi"
!insertmacro LANG_STRING CHEPHONETIC "Phonetic"


!insertmacro LANG_STRING SecMain_DESC "Install the $(PRODUCT_NAME) main program to your computer."
!insertmacro LANG_STRING IME_SECTION_GROUP_DESC "Dayi, Cangjie and Chewing input method modules"
!insertmacro LANG_STRING PYTHON_CHT_SECTION_GROUP_DESC "Traditional Chinese"
!insertmacro LANG_STRING chewing_DESC "Install Chewing input method module."
!insertmacro LANG_STRING checj_DESC "Install Cangjie input method module."
!insertmacro LANG_STRING cheliu_DESC "Install Shiamy input method module."
!insertmacro LANG_STRING chearray_DESC "Install Array input method module."
!insertmacro LANG_STRING chedayi_DESC "Install Dayi input method module."
!insertmacro LANG_STRING chepinyin_DESC "Install Pinyin input method module."
!insertmacro LANG_STRING chesimplex_DESC "Install Quick input method module."
!insertmacro LANG_STRING chephonetic_DESC "Install Phonetic input method module."
!insertmacro LANG_STRING cheez_DESC "Install EZ Input method module."
!insertmacro LANG_STRING rime_DESC "Install Rime input method engine, 内含拼音、注音、仓颉、五笔、粤拼、吴语等数种输入方案。"
!insertmacro LANG_STRING cheeng_DESC "Install Eng-Num input method module."
!insertmacro LANG_STRING braille_chewing_DESC "Install Braille Chewing input method module."

!insertmacro LANG_STRING SET_CHEWING "Setup Chewing input method"
!insertmacro LANG_STRING SET_CHEWING_PHRASES "Edit Chewing phrases"

!insertmacro LANG_STRING SET_CHECJ "Setup Cangjie input method"
!insertmacro LANG_STRING SET_CHEDAYI "Setup Dayi input method"
!insertmacro LANG_STRING SET_CHEPHONETIC "Setup Phonetic input method"

!insertmacro LANG_STRING UNINSTALL_PIME "Uninstall WIME"
!insertmacro LANG_STRING REPORT_ISSUE "Report a problem"
!insertmacro LANG_STRING UNINSTALL_KEEPS_DATA "Uninstalling keeps your settings and learned words in %APPDATA%\PIME; a new installation uses them again. To remove them too, delete that folder after uninstalling."