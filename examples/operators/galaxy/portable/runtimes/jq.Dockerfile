ARG XSTREAM_BASE
FROM ${XSTREAM_BASE}
COPY jq /opt/galaxy/bin/jq
COPY jq.COPYING /opt/galaxy/licenses/jq.COPYING
