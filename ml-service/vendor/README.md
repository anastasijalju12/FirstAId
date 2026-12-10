Optional offline inputs of the ML image (git-ignored except this file).

`python ml-service/docker/vendor.py` fills this folder with the pinned wheels and the model (about 320 MB, verified).
The Docker build then uses them and needs no network. Use this where HTTPS inside Docker is blocked or intercepted,
for example by antivirus TLS scanning. Without these files, the build downloads the same pinned inputs itself.
