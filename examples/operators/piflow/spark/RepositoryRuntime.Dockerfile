ARG SPARK_BASE
FROM ${SPARK_BASE}
COPY lib/ /opt/lib/
ENV JAVA_TOOL_OPTIONS="-XX:MaxRAMPercentage=66 -XX:ActiveProcessorCount=2 -Djava.awt.headless=true -Duser.home=/tmp -Duser.timezone=UTC -Dorg.xerial.snappy.lib.path=/opt/native -DZstdNativePath=/opt/native/libzstd-jni.so --add-opens=java.base/sun.nio.ch=ALL-UNNAMED"
