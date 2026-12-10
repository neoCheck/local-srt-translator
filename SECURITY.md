# Security policy

## Supported versions

Security fixes go into the latest release and the `master` branch. Older releases are not patched.

## Reporting a vulnerability

Please **do not** report security issues in public issues, pull requests or discussions.

Report them privately instead, with GitHub's private vulnerability reporting: the **Report a vulnerability** button on the repository's [Security tab](https://github.com/neoCheck/local-srt-translator/security/advisories/new).

Include what you found, how to reproduce it (the command, a minimal input file, your OS and Python version), and what an attacker could achieve. Never send copyrighted subtitles; a small synthetic file is enough.

You should get an answer within 7 days. Once the issue is confirmed, we will agree on a disclosure date with you, fix it, and credit you in the release notes unless you prefer otherwise.

## Scope and security notes

These are the places where local-srt-translator handles untrusted data or talks to the network:

- **Input files.** SRT files are parsed in Python. Media files are opened with PyAV, which bundles the FFmpeg libraries, so a crafted media file can reach FFmpeg's demuxers (the video is never decoded). Keep the tool up to date to get PyAV's FFmpeg fixes.
- **Model downloads.** On first use for a language pair, the Argos Translate package index and models are downloaded over HTTPS. The index publishes no checksums, so a downloaded package is checked for its size, a valid ZIP structure, safe paths, and the expected language pair before it is installed into the model directory.
- **Remote translation.** With `--endpoint`, cue text and the API key are sent to that server. Use `https://` for servers that are not on your machine. The API key is never logged.
- **No child processes.** The application never starts other programs; tests enforce this.

Dependencies are audited with `pip-audit` in CI and updated by Dependabot. One advisory is deliberately ignored: **PYSEC-2026-3075** (CVE-2026-54499, an unsafe `torch.load` fallback in stanza's model loader), because local-srt-translator always uses the MiniSBD sentence splitter and so never loads a stanza model. [`CONTRIBUTING.md`](CONTRIBUTING.md#security-audit) explains when the ignore can be removed.
