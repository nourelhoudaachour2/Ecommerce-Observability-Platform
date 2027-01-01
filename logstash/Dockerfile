ARG ELASTIC_VERSION
FROM docker.elastic.co/logstash/logstash:${ELASTIC_VERSION}

COPY pipelines.yml /usr/share/logstash/config/pipelines.yml
