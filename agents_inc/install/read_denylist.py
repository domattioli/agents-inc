"""Secret-file read denies shared by dispatch profiles."""

# Single read deny list for Claude delegates (--settings Read denies) and Codex delegates
# (anchored /**/ none profile entries); dispatch slot screens are separate and not derived from it.
SECRET_READ_GLOBS = (
    "**/.env", "**/.env.*", "**/*.env", "**/*.pem", "**/*.key", "**/id_rsa*", "**/id_ed25519*", "**/.netrc",
    "**/.npmrc", "**/.pypirc", "**/credentials*", "**/*.p12", "**/*.pfx", "**/.aws/**", "**/.ssh/**", "**/.gnupg/**",
    "**/.git-credentials", "**/*.jks", "**/*.keystore", "**/*.tfvars", "**/.kube/**",
    "**/.docker/config.json", "**/secrets.*", "**/service-account*.json", "**/.htpasswd",
    "**/.config/gh/hosts.yml", "**/.config/gcloud/**")

