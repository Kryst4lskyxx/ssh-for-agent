FROM debian:bookworm-slim
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        python3 python3-jsonschema openssh-client openssh-server systemd util-linux \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m -g users operator && useradd -m agent && useradd -m remote \
    && passwd -d remote && mkdir -p /run/sshd
WORKDIR /opt/fixture
COPY ssh_for_agent ssh_for_agent
RUN cp -R ssh_for_agent /usr/lib/python3/dist-packages/
COPY tests/integration/run.py run.py
CMD ["/usr/bin/python3", "run.py"]
