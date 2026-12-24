Pluteus - a small server for your books, comics, music and video. MIT licence.
https://github.com/Erlbon/pluteus

Start the server:
    ./pluteus
The first time it asks for a name, a password and a folder. Then it opens the admin page in your browser.
Other devices on your network can open the login page at once, so use a long password.

WARNING: Do not open Pluteus to the internet without HTTPS. Read this first:
https://github.com/Erlbon/pluteus/blob/main/docs/internet.md

Share one folder on this network, with a QR code for a phone. Ctrl+C stops it:
    ./pluteus share ~/Books --private          only people with the code or the link
    ./pluteus share ~/Books --upload           they can also upload files (this includes --private)
    ./pluteus share ~/Books                    WARNING: everyone on this network can read the folder

Start the server at boot: see pluteus.service, and
https://github.com/Erlbon/pluteus/blob/main/docs/running.md

CBR and CB7 comics need the tool bsdtar. On Debian and Ubuntu:  sudo apt install libarchive-tools
