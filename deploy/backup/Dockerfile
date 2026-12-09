FROM alpine:3.21
RUN apk add --no-cache bash postgresql16-client mariadb-client mariadb-connector-c rclone age tar gzip coreutils tzdata ca-certificates \
    && adduser -D -u 10002 backup
COPY backup.sh run-daily.sh restore.sh /usr/local/bin/
RUN chmod 0755 /usr/local/bin/backup.sh /usr/local/bin/run-daily.sh /usr/local/bin/restore.sh
# A folder for a try on a Mac (docker-compose.local.yml). A named volume takes the owner of this folder.
RUN mkdir /backups && chown backup /backups
USER backup
WORKDIR /home/backup
CMD ["/usr/local/bin/run-daily.sh"]
