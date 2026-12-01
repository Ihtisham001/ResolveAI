# Common-password data

`common_passwords_12plus.txt` is derived from **Pwdb_top-100000.txt** in
[SecLists](https://github.com/danielmiessler/SecLists) (`Passwords/Common-Credentials/`),
git blob SHA `40d73752607deaab8aec6740a92d6165887858c9`, downloaded 2026-12-02.

SecLists is licensed under the MIT License, Copyright (c) 2018 Daniel Miessler; the full
licence text is in `LICENSE-SecLists` next to this file.

Derivation: only entries of 12 or more characters were kept (the password policy already rejects
shorter passwords), Unicode NFKC-normalised, case-folded, de-duplicated and sorted.
It is used only to reject weak passwords (SECURITY_DESIGN.md §2); it contains no credentials of
this project.
