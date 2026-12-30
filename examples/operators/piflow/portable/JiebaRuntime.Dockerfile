ARG BASE_IMAGE
FROM ${BASE_IMAGE}
COPY site-packages/ /opt/python/lib/python3.12/site-packages/
