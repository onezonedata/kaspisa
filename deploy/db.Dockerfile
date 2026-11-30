# Образ kaspisa-db (ADR 0041): postgres:17 со скриптами ролей, копий и секретов для установки
# одним compose-файлом. Контекст сборки — папка deploy/. Скрипты запускаются как `bash файл`.
FROM postgres:17
COPY postgres/10-roles.sql postgres/grants.sql /docker-entrypoint-initdb.d/
COPY backup.sh /opt/kaspisa/deploy/backup.sh
COPY postgres/grants.sql /opt/kaspisa/deploy/postgres/grants.sql
COPY compose/*.sh /opt/kaspisa/deploy/compose/
