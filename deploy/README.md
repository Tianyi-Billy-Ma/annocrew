# Deploying annocrew for a team

This folder runs annocrew the way CI tests it:

- **PostgreSQL 17** stores the data.
- **The app** is annocrew with label-studio 1.23.2 from PyPI, the release the tests run on, on the official Python image. It runs uWSGI, Label Studio's own production server. (Label Studio's Docker image `heartexlabs/label-studio:1.23.2` reports its version as 1.23.0, so annocrew refuses to start on it.)
- **Caddy** handles HTTPS.

Every image is pinned to a version and a digest. pip picks label-studio's dependencies when the image is built, within the versions label-studio 1.23.2 allows. The setup is three files: [`compose.yaml`](https://github.com/Tianyi-Billy-Ma/annocrew/blob/main/deploy/compose.yaml), [`Caddyfile`](https://github.com/Tianyi-Billy-Ma/annocrew/blob/main/deploy/Caddyfile) and [`Dockerfile`](https://github.com/Tianyi-Billy-Ma/annocrew/blob/main/deploy/Dockerfile). There are no demo users and no default passwords.

## Start

You need:

- a server with Docker and Docker Compose v2;
- a DNS name that points to the server;
- ports 80 and 443 open to the people who will use it.

Caddy gets and renews a Let's Encrypt certificate for that name by itself.

```sh
git clone --depth 1 --branch v0.2.0 https://github.com/Tianyi-Billy-Ma/annocrew.git
cd annocrew/deploy
umask 077   # .env holds the database password and the secret key
cat > .env <<EOF
ANNOCREW_DOMAIN=labels.example.org
POSTGRES_PASSWORD=$(openssl rand -hex 32)
SECRET_KEY=$(openssl rand -hex 32)
EOF
docker compose up -d --build
```

Nothing starts while any of the three settings is missing. `ANNOCREW_DOMAIN` is the bare hostname: no `https://`, port or path. The generated values need no quotes. If you write your own, edit `.env` itself and put the value in single quotes (`SECRET_KEY='a$b #c'`); otherwise Docker Compose can change or cut a value that has `$`, `#`, spaces or quotes, without an error. Keep `.env` with your backups:

- `SECRET_KEY` signs sessions and API tokens.
- `POSTGRES_PASSWORD` is set in the database the first time it starts. Changing it in `.env` later does not change it there.

**Without a public DNS name**, for example on an intranet, add `ANNOCREW_TLS='tls internal'` to `.env`. Caddy then signs the certificate itself, and browsers warn until people trust Caddy's root certificate.

**What is reachable.** Only Caddy publishes ports (80 and 443), on every address of the server; to listen on one address only, add `ANNOCREW_LISTEN=<that address>` to `.env`. The app (uWSGI on port 8000) and PostgreSQL are reachable only by the other containers. Keep it that way.

Caddy sends every request to the app, uploaded files included, and never reads the data volume itself, so every file goes through annocrew's isolation checks. If you put another proxy in front instead, do not let it serve `/data/` from disk.

## The first manager

```sh
docker compose exec app annocrew init --username you@example.org
```

The command asks for a password. This account owns the organization, so it is a manager. It is also a Django superuser.

Everyone else joins through the invite link, which a manager finds on Label Studio's organization page. They start as annotators. Promote people on annocrew's **Projects & team** page.

## Settings

`compose.yaml` sets the following for the app. They are all Label Studio's own settings:

- the database settings;
- `SECRET_KEY`;
- `LABEL_STUDIO_HOST=https://<your domain>`, which absolute links use;
- `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`, set to your domain only;
- secure cookies.

Put other settings in a new file, `compose.override.yaml`, next to `compose.yaml`. Docker Compose reads both, and git ignores yours. Do not edit the files that come with this folder: an upgrade replaces them. For example, this turns off upstream's analytics (see [Known gaps](https://github.com/Tianyi-Billy-Ma/annocrew#known-gaps)):

```yaml
services:
  app:
    environment:
      COLLECT_ANALYTICS: "false"
```

Run `docker compose up -d` after a change. annocrew must be served at the root of its domain, not under a subpath.

## Back up

```sh
umask 077   # only you can read the files
docker compose stop app   # so that the two files match
docker compose exec -T db pg_dump -U annocrew -Fc annocrew > annocrew-db.dump
docker compose run --rm --no-deps -T --entrypoint tar app -C /data -czf - . > annocrew-data.tar.gz
docker compose start app
```

The site is down while this runs. The commands overwrite an earlier backup in this folder, so move that one away first.

The first file is the database: users, roles, projects, tasks, annotations and assignments. The second holds the uploaded files. Check that both can be read to the end:

```sh
docker compose exec -T db pg_restore -f /dev/null < annocrew-db.dump && tar -tzf annocrew-data.tar.gz > /dev/null && echo 'backup OK'
```

If it does not print `backup OK`, the backup is not usable. Keep `.env` with the two files, and keep a copy of all three on another machine.

## Restore

Start from an empty install with the same `.env`, for example on a new server. To wipe the current one, run `docker compose down -v`.

**`docker compose down -v` cannot be undone.** Run it only after the check above printed `backup OK` and the backup and `.env` are copied elsewhere. It deletes:

- the database;
- the uploaded files;
- Caddy's certificates, which are not in the backup. With `tls internal` this includes its root certificate, so everyone must trust a new one. Otherwise Caddy requests a new certificate, and Let's Encrypt limits how often it issues one for the same name.

Then run these one at a time, and stop if one reports an error. `pg_restore` stops at the first error and then changes nothing.

```sh
docker compose up -d --wait db
docker compose exec -T db pg_restore -U annocrew -d annocrew --clean --if-exists --single-transaction < annocrew-db.dump
docker compose run --rm --no-deps -T --entrypoint tar app -C /data -xzf - < annocrew-data.tar.gz
docker compose up -d
```

## Upgrade

Back up first. Then switch to the new release's version of this folder, and rebuild. The annocrew version is set in one place, the `ANNOCREW_PACKAGE` line of `Dockerfile`:

```sh
git fetch --depth 1 origin tag v0.2.1 && git checkout v0.2.1   # the new release's tag
docker compose up -d --build
```

Your `.env` and `compose.override.yaml` stay as they are. The app applies database migrations when it starts.

To update PostgreSQL within version 17 yourself, set `image:` for `db` in `compose.override.yaml`. Do not set version 18 or later there: it cannot read version 17's data and keeps its own in another folder.

## What CI checks

Every pull request starts these exact files. The only change is that the app installs the wheel built from the pull request instead of annocrew from PyPI. The [`deploy` and `upgrade` jobs](https://github.com/Tianyi-Billy-Ma/annocrew/blob/main/.github/workflows/tests.yml) then check:

- Nothing starts without `.env`.
- Only Caddy is reachable from outside (CI sets `ANNOCREW_LISTEN=127.0.0.1`, because some GitHub runners hold 127.0.0.2:443).
- The first-manager command works.
- The browser walkthrough passes through HTTPS.
- [`tests/proxy_check.py`](https://github.com/Tianyi-Billy-Ma/annocrew/blob/main/tests/proxy_check.py) checks secure cookies, CSRF, redirects, absolute links, static files, the manager pages, the agreement CSV and the invite link. It also checks that no annotator or signed-out visitor can fetch another annotator's uploaded file, by any of about 40 paths or with forged proxy headers, through Caddy or directly from the app.
- A team created with annocrew 0.1.0 keeps its assignments, roles and added settings after the upgrade above.
- The backup, its check and the restore above bring everything back.
