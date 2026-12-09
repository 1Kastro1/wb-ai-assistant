# VPS disk safeguards

The updater refuses to run below 20 GiB available on the application and Docker filesystems, and 5 GiB at /var/backups. It checks again before building. These are conservative minimums, not an estimate of every future build or a guarantee against exhaustion. An existing installed updater must be replaced with this reviewed version before these checks apply.

All six assistant Compose services use json-file logs with 10 MiB rotation and three files. This applies when containers are recreated. It does not configure other projects or the global Docker daemon.

The updater tags the running backend and frontend images as previous-verified before replacing containers. The tag is a reference to the running image, not independent proof of its health or a complete database rollback. No global pruning, volume deletion, model removal or automatic deletion of legacy tags is performed by this change.

The backend currently installs torch from the normal package index, which can pull large accelerator libraries. CPU-only dependency changes require checking the pinned wheel availability and voice features. Do not remove torch or modify its installation blindly. Existing Docker cache can overlap multiple projects and cannot safely be attributed by image name alone.

Manual diagnostics: df -h /; docker system df. Never delete /var/lib/containerd directly.
