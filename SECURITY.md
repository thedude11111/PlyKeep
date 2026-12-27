## Reporting security concerns

Please keep security-sensitive details out of public issues. Use **Security → Report a vulnerability** on the project's repository if private reporting is enabled. If it is unavailable, request a private contact route from the maintainer without describing the vulnerability in public.

Include the affected version, device type, expected behaviour, impact and a minimal reproduction using a disposable game. Remove device serials, usernames, network addresses and folder paths. Never send passwords, private keys, QR codes, application databases, original logs or backups.

### Operating boundaries

- Keep the dashboard on loopback. Pair only on a trusted network with a PC you control. The optional Windows phone receiver uses a separate listener on TCP 8767. Leave it off on public networks and avoid router port forwarding.
- Keep game backups private and separate from installers. An archive can hold other people's names and the entire raw session. Import only files you trust.
- Check package hashes against an independently trusted release record. A checksum next to a download establishes file integrity but cannot establish who published it. Stop if Android reports a signer mismatch.
- Use the latest reviewed beta available to you. The project has no guaranteed support window or response time. Hardware coverage and remaining limitations are in [verification](docs/verification.md).
