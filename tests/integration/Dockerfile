FROM alpine:3
RUN apk add --no-cache python3 py3-jsonschema openssh-server openssh-client \
    && adduser -D operator && adduser -D agent && adduser -D remote \
    && passwd -u remote
WORKDIR /opt/fixture
COPY ssh_for_agent ssh_for_agent
COPY tests/integration/run.py run.py
CMD ["/usr/bin/python3", "run.py"]
