# Quick start

This runs Jobarr on one machine with Docker. It takes a few minutes, plus the
first image build.

1. **What you need.** Docker with Compose v2 (check with `docker compose version`),
   git, and a Claude subscription. On Windows, use WSL2 and run everything below
   inside it. Clone the repo inside the WSL2 Linux filesystem (your home folder
   there), not under `/mnt/c`.

2. **Get the code.**

       git clone https://github.com/Orbito7/jobarr.git
       cd jobarr

3. **Run the setup script.**

       scripts/setup.sh

   It asks you to choose a Jobarr password. To skip the prompt, pipe the password
   in (`printf '%s\n' 'my-password' | scripts/setup.sh`) or set
   `JOBARR_SETUP_PASSWORD`. It then writes `.env` and creates the
   `data/` folders. You should see `Wrote .../.env`, then a short "Next:" list.
   If `.env` already exists, the script leaves it alone.

4. **Start it, then sign in to Claude once.** Run these two commands from the
   repo folder. The first one starts everything, including the worker container
   (`claude-code`). The worker does nothing until you sign in to Claude and queue
   a run.

       docker compose -f deploy/compose.yaml --env-file .env up -d --build --remove-orphans

   The first build takes a while. When it ends, sign in:

       docker compose -f deploy/compose.yaml --env-file .env exec claude-code claude

   Type `/login`, follow the prompts, then type `/exit`.

5. **Open the page and follow "Get set up".** Go to http://localhost:5050 (or
   your own port, see "Change the port" below) and
   log in with the password you chose in step 3. Home shows a "Get set up"
   card with three steps: Sign in to Claude, Add your resume and details, Try it
   on a job. Follow it from the top. Times show in the timezone in `.env` (`TZ`);
   change it there and run the start command again.

   **If Home says "Sign in to Claude".** The card shows this when the worker
   cannot find a Claude login. Run this from the repo folder, type `/login`,
   follow the prompts, then type `/exit`:

       docker compose -f deploy/compose.yaml --env-file .env exec claude-code claude

   Reload Home. The step ticks off.

## Change the port

Jobarr listens on `127.0.0.1:5050` by default. To use another port, add this line
to `.env`, for example for port 8080:

    JOBARR_PUBLISH=127.0.0.1:8080

Run the start command again. The page is then at http://localhost:8080. Keep
`127.0.0.1` unless you know why you want other devices to reach it.

## Troubleshooting

**The app exits with "unable to open database file".** The container user cannot
write to `data/`. `compose.yaml` runs the containers as `PUID:PGID` from `.env`,
and `setup.sh` fills those in with your user and group ids. Under rootless Docker,
your own user appears as uid 0 inside the container, so those ids point at the
wrong user. In `.env`, set:

    PUID=0
    PGID=0

Then run the start command again (the `--build` flag rebuilds the worker image).

## Where your data is

Everything you create is in the `data/` folder inside the repo: the databases,
your config files, the resumes and cover letters the worker writes, the Claude
login and the logs. It is not in git. Back up `data/` and your `.env`.

## Turn on the job feed

The job feed poller is off by default. To run it, add `--profile feed`:

    docker compose -f deploy/compose.yaml --env-file .env --profile feed up -d --build --remove-orphans

Setup copied example config files into `data/config/`. Edit these two:

- `data/config/filters.yml` decides which jobs show up.
- `data/config/companies.yml` lists the companies to watch.

The poller runs every 30 minutes by default.

## Update

    git pull
    docker compose -f deploy/compose.yaml --env-file .env up -d --build --remove-orphans

If you use the job feed, add `--profile feed` to that command, as above. Your
`data/` folder is not touched.
