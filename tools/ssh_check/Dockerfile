# Run from the repository root in Bash or PowerShell 7.4+. Build needs package access.
# git archive HEAD dgtledger requirements.txt tests/test_linux_serial.py tools/ssh_check | docker build --platform linux/arm64 -f tools/ssh_check/Dockerfile -t dgt-ssh-check -
# docker run --rm --network none --platform linux/arm64 --read-only --cap-drop ALL --security-opt no-new-privileges:true --memory 512m --cpus 1 --tmpfs /home/trial:size=8M,mode=0700,uid=1000,gid=1000 dgt-ssh-check
#
# The disposable account has no password login. Keep any install-time host keys
# out of the image. The trial creates its own pair inside a private tmpfs.
FROM python:3.13-slim
RUN --mount=type=tmpfs,target=/etc/ssh \
    apt-get update -qq \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends openssh-server >/dev/null \
    && useradd -M -p '*' -s /bin/sh -u 1000 trial
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY dgtledger ./dgtledger
COPY tests/test_linux_serial.py tools/ssh_check/check.py ./
USER 1000:1000
CMD ["python", "-B", "-u", "check.py"]
