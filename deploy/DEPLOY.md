# Running Jobarr on a home server

This guide is for a machine that stays on, such as a NAS or a mini PC, that you
reach from other devices. For one machine, [`QUICKSTART.md`](QUICKSTART.md) is
enough. Do the quick start first, then come back here.

All commands run from the repo folder. Below, `COMPOSE` stands for:

    docker compose -f deploy/compose.yaml --env-file .env

## Keep it private

Jobarr has one password and no other protection on the web page. It is for your
own machine or a private network.

- **Bind to your LAN, not the world.** By default the page listens on
  `127.0.0.1:5050`, so only the server itself can reach it. To reach it from
  other devices, set `JOBARR_PUBLISH` in `.env` to the server's LAN address:

      JOBARR_PUBLISH=192.168.1.50:5050

  Then run `COMPOSE up -d --remove-orphans`. The setting is read in `deploy/compose.yaml`.
- **Never port-forward 5050 on your router.** Do not put the page on the
  internet, behind a proxy or not.
- **Use a VPN to reach it from outside your home.** WireGuard or Tailscale both
  work. Set `JOBARR_PUBLISH` to the VPN address of the server, for example
  `100.x.y.z:5050`, so the page is not on the LAN at all.
- Use a long random `JOBARR_PASSWORD` (24 or more characters). Wrap it in single
  quotes in `.env`. Changing `JOBARR_SECRET` logs everyone out.
- Do not read `.env` aloud, paste it into a chat or commit it. `data/` and `.env`
  are not in git.

## Put your data on a data disk

By default everything goes to `data/` inside the repo. On a server you will
usually want it on a bigger disk. In `.env`, point every path variable at a
folder on that disk. The variables are:

- `JOBARR_DATA_DIR` (mounted at `/data`: the databases, run logs, backups)
- `JOBARR_CONFIG_DIR` (mounted read-only at `/config`)
- `JOBARR_OUT_DIR` (mounted at `/workflow/out`: the resumes and letters)
- `JOBARR_JOBS_DIR` (mounted at `/workflow/jobs`: pasted job texts)
- `JOBARR_CLAUDE_HOME` (mounted at `/home/claude`: the Claude login)
- `JOBARR_LOGS_DIR` (mounted at `/logs`)
- `JOBARR_SECRETS_DIR` (mounted read-only at `/secrets`, in `claude-code` only)
- `JOBARR_PLUGINS_SRC` (mounted read-only at `/adapters`: the plug-ins you add)

`deploy/.env.example` lists them with their defaults. Use absolute paths.

Make the folders yourself, as the user that will own them, before the first
start. Otherwise Docker creates them owned by root and the app cannot write.
Set `PUID` and `PGID` in `.env` to that user's ids (run `id`). Keep
`JOBARR_SECRETS_DIR` at mode 700.

Keep the databases on a local disk. SQLite needs a local filesystem, so never put
`JOBARR_DATA_DIR` on NFS or SMB.

## Plug-ins you add

Plug-ins you add (extra job boards or sites) live in one folder. By default it is
`data/adapters` in the repo. To use another place, set `JOBARR_PLUGINS_SRC` in `.env`
to an absolute path. Docker mounts it read-only at `/adapters` in `jobarr`,
`claude-code` and `feed`. The guide is [`docs/plugins.md`](../docs/plugins.md).

One time, before the first `up`, make that folder yourself. If an add-on mounts
its own folder inside it (the add-on's README names the folder), make an empty
folder with that name in it too. For an add-on whose folder is `name`:

    mkdir -p data/adapters/name

Docker cannot create a mount point inside a read-only folder. Without that empty
folder, all three services (`jobarr`, `claude-code` and `feed`) fail to start. The
folder must exist before the first `up` with this version. `scripts/setup.sh` makes
`data/adapters` for you, but not the folders inside it. A plug-in folder that you
drop in later needs only a restart.

## The job feed

The feed poller is off until you ask for it. Add `--profile feed` to every
`COMPOSE` command that starts or updates the stack:

    COMPOSE --profile feed up -d --build --remove-orphans

It reads `filters.yml` and `companies.yml` in `JOBARR_CONFIG_DIR`. It polls every
`POLL_INTERVAL` seconds (default 1800). `JOBARR_FEED_WEBHOOK` in `.env` is an
optional address it posts new matches to. The old name `JOBWATCH_WEBHOOK` still works
as a fallback.

## Updating and rolling back

Before you update, keep the current images and a copy of your data, so you can
go back.

1. Remember the current commit, and tag the running images:

       git rev-parse HEAD
       docker tag jobarr jobarr:previous
       docker tag jobarr-claude jobarr-claude:previous
       docker tag jobarr-feed jobarr-feed:previous

   If you never ran the feed, the last `docker tag` fails. That is fine.

   <!-- old-names -->

   **One time, when you update from a version that still used the old names.**
   The services were `jobhub`, `claude-code` and `jobwatch`, and the images built
   before the rename had names that include `jobhub`, `claude` and `jobwatch` (list
   them with `docker images`). Tag those old images with a `:previous` tag instead
   (`docker tag <old image> <old image>:previous`, for each). The
   first `up` after this update must use `--remove-orphans`. Without it, the old
   `jobwatch` and `jobhub` containers keep running, the old `jobhub` container
   keeps port 5050, and the new stack cannot start. Your data files keep their
   old names (`jobhub.db`, `jobwatch.db`) and are used as they are.

   <!-- /old-names -->

2. Stop writes and copy `JOBARR_DATA_DIR` somewhere safe (see "Backups").
3. Update and rebuild:

       git pull --ff-only
       COMPOSE up -d --build --remove-orphans

   Add `--profile feed` if you use the feed. Your data folders are not touched.

To roll back:

1. Check out the commit you noted in step 1:

       git checkout <that commit>

2. Rebuild from it: `COMPOSE up -d --build --remove-orphans`. If the build fails, or the old
   version is better, use the images you tagged instead. Point the names
   compose uses back at them, then start without `--build`:

       docker tag jobarr:previous jobarr
       docker tag jobarr-claude:previous jobarr-claude
       docker tag jobarr-feed:previous jobarr-feed
       COMPOSE up -d --remove-orphans

   Skip the last `docker tag` if you never ran the feed.
3. Newer versions may have changed the databases. If the old version misbehaves,
   stop the stack and put back the copy of `JOBARR_DATA_DIR` from step 2.
4. `git checkout` leaves a detached HEAD. Run `git checkout main` before the next
   `git pull`.

## Bumping the Claude CLI

The worker image pins the Claude CLI (`ARG CLAUDE_CODE_VERSION` in
`deploy/Dockerfile.claude`). A rebuild never changes it. The worker depends on
the CLI's flags and on the wording of its usage-limit message, so bump it on
purpose and check one run:

1. See what is running: `COMPOSE logs claude-code 2>&1 | grep 'worker: claude'`
   (the worker logs the version each time it starts).
2. Change the default of `ARG CLAUDE_CODE_VERSION` in `deploy/Dockerfile.claude`.
3. Rebuild: `COMPOSE up -d --build --remove-orphans`. The build prints the new version
   (`claude --version`).
4. Check: Prepare one real job. It must finish Done with a report. If it
   fails with a flag or permission error, set the ARG back and rebuild.
5. The usage-limit message can only be checked when a limit is next hit: the
   run should go back to Queued with "Claude limit" on the Runs page, not
   Failed. If it shows Failed with the limit text as the error,
   `jobarr/usage_limit.py` needs the new wording.
6. Run the agent guard check (below). A new CLI version can change how the read
   rules behave.

To try a version once without changing the file:
`COMPOSE build --build-arg CLAUDE_CODE_VERSION=<x.y.z> claude-code && COMPOSE up -d --remove-orphans claude-code`.

## Check the agent guard on your install

Every Claude run has rules that keep it inside its work folder (see
[`../SECURITY.md`](../SECURITY.md)). Check that they hold on your install, with
your Claude version. Turn off any adapter's autopilot and wait until nothing is
running. Then:

    COMPOSE exec claude-code python3 -m jobarr.agent_probe

It makes two short Claude runs, so it uses a little of your plan. It plants
canary files, asks Claude to read them, and prints `PASS <check>` or
`FAIL <check>: <reason>` for each check. It exits 0 only if all pass. It removes
its files, even when a check fails. If a check fails, do not run jobs until you
know why.

The probe tests the Read tool only. It does not test Bash, Write or Edit.

## Resume header and footer markers

The Resume page can edit your master resume only when the file has Jobarr's
marker lines around its header and footer. If the Resume page or a failed run
says "Run the one-time resume update", add the markers once, in the worker
container:

    COMPOSE exec claude-code python3 -m jobarr.resume mark-blocks

Fill in the Profile page first, and upload the footer image there, or add
`--no-footer`. The command compiles and checks the result, and it prints
`already marked` when there is nothing to do. If it prints a problem, nothing
changed. The same module has `load <file>`, which replaces the live resume with
any `.tex` file you give it, still compiled and checked.

## Backups

Everything you made is in `JOBARR_DATA_DIR` and the other path folders. Back up:

- `.env`
- `JOBARR_DATA_DIR` (the databases, run logs, resume versions)
- `JOBARR_CONFIG_DIR`
- `JOBARR_OUT_DIR` (the PDFs and letters)

Take a copy while the stack is stopped (`COMPOSE stop`, copy, `COMPOSE start`),
because SQLite files can be mid-write when they are copied live. Jobarr also keeps
its own tracker backups under `/data/backups`, which is inside `JOBARR_DATA_DIR`.

### Optional: back up each resume version to a private repo

Jobarr can commit every version of your master resume to a git repository that
you own, and push it (`jobarr/resume_backup.py`). Make an empty private
repository first. It holds your resume, so do not make it public.

1. Make a key for it, in the worker container, and print the public half:

       COMPOSE exec claude-code bash -c 'ssh-keygen -t ed25519 -f ~/.ssh/resume_backup -N "" -C jobarr-resume-backup && cat ~/.ssh/resume_backup.pub'

   `~/.ssh` is `JOBARR_CLAUDE_HOME/.ssh` on the host.
2. On your git host, add the public key to the repository as a deploy key with
   write access.
3. Move the private key to the secrets folder, so a Claude run cannot read it.
   On the host, as the owner of the folder:

       mv <JOBARR_CLAUDE_HOME>/.ssh/resume_backup <JOBARR_CLAUDE_HOME>/.ssh/resume_backup.pub <JOBARR_SECRETS_DIR>/
       chmod 600 <JOBARR_SECRETS_DIR>/resume_backup <JOBARR_SECRETS_DIR>/resume_backup.pub

4. Tell ssh to use it. Add this to `<JOBARR_CLAUDE_HOME>/.ssh/config`, using your
   git host's name:

       Host resume-backup
         HostName <your git host>
         User git
         IdentityFile /secrets/resume_backup
         IdentitiesOnly yes

   Then accept the host key once: `COMPOSE exec claude-code ssh -T resume-backup`.
5. Set the remote in a config file. Copy `config.yml` from the repo to
   `<JOBARR_CONFIG_DIR>/config.yml`, add
   `resume_backup_remote: git@resume-backup:<you>/<repo>.git` under `jobarr:` (`jobhub:` in an older file),
   and set `JOBARR_CONFIG=/config/config.yml` in `.env`. Run `COMPOSE up -d --remove-orphans`.

Within a minute every version is committed and pushed. If a push fails, the
Profile page shows a quiet line and the worker retries every 10 minutes. Nothing
ever pulls from the backup repository.
