ARG ELASTIC_VERSION
FROM docker.elastic.co/kibana/kibana:${ELASTIC_VERSION}

# Police Plus Jakarta Sans, la meme que NEXORA, a la place de Inter
ARG FONTS=/usr/share/kibana/node_modules/@kbn/core-apps-server-internal/assets/fonts/inter
COPY fonts/Light.woff2 ${FONTS}/Inter-Light.woff2
COPY fonts/Regular.woff2 ${FONTS}/Inter-Regular.woff2
COPY fonts/Medium.woff2 ${FONTS}/Inter-Medium.woff2
COPY fonts/SemiBold.woff2 ${FONTS}/Inter-SemiBold.woff2
COPY fonts/Bold.woff2 ${FONTS}/Inter-Bold.woff2
COPY fonts/ExtraBold.woff2 ${FONTS}/Inter-ExtraBold.woff2
