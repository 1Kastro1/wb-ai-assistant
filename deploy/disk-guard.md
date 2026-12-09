# VPS disk safeguards

The updater requires at least 20 GiB free on the application and Docker filesystems and 5 GiB at /var/backups, and rechecks Docker storage before building. These are conservative minimums, not guarantees against exhaustion. Install the reviewed updater before relying on these checks.

The six assistant Compose services rotate json-file logs at 10 MiB with three files per container. This applies when containers are recreated; other projects and daemon-wide settings are unchanged.

Before building, running backend and frontend images are tagged as rollback candidates. Only after successful health checks and backup retention are candidates promoted to previous-verified. Obsolete managed rollback images are removed only if they have no other tags or repository digests, without force. Historical tags, volumes, models and shared build cache are not pruned. Image rollback is not a substitute for database recovery.

The Dockerfile resolves the pinned PyTorch CPU wheel from the official CPU index, installs locked dependencies, and checks that CUDA and NVIDIA packages are absent. The Backend CPU image workflow builds the image, imports PyTorch and Vosk, checks dependencies, reports image size and enforces a provisional 4 GB ceiling. Full speech recognition and production deployment still require validation.

Manual diagnostics: df -h /; docker system df. Never delete /var/lib/containerd directly.
