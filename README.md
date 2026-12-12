# MassBank Submission Portal

This repository contains the submission portal for MassBank-data, together with a test
setup that runs the portal inside the MassBank website. The goal of the test setup is to
see how the two can work together, and to deploy the portal the same way MassBank itself
is deployed (Kubernetes + Helm), so it could be picked up by the MassBank team later
without much extra work.

It's still a test setup. Some decisions are open and need to be discussed with the
MassBank team (see the end of this file).


## How the test setup looks

Everything runs under one domain:

```
https://<host>/MassBank            MassBank website, with an extra "Submit" menu item
https://<host>/MassBank/submit     the portal, shown inside the MassBank page
https://<host>/MassBank-submit     the portal on its own
https://<host>/MassBank-api        MassBank API (and the other MassBank services)
```

In Kubernetes there are two Helm releases in the same namespace:

- `massbank`, installed from MassBank's own Helm chart. The chart itself isn't changed,
  we only use our own values file.
- `massbank-submission-portal`, installed from the chart in this repository.

The portal uses MassBank's Postgres server, but with its own database (`submissions`)
and, by default, its own database user. That user can only access the portal's database,
not the MassBank data.

The Submit page itself is part of the MassBank website code (MassBank3), not of this
repository. For now it only exists in a fork of MassBank3 (branch `submission-portal`).
The idea is to propose it to MassBank as an optional setting that is off by default.

All of this is tested on a single VM with k3s, using MassBank's chart version 0.1.10.
The values we used are in `deploy/eci/`.

## Repository layout

```
app/                    the application (FastAPI with Jinja templates)
alembic/                database migrations
tools/splash-helper/    source of the SPLASH helper
charts/massbank-submission-portal/    Helm chart
deploy/eci/             values files of our test cluster (no secrets in there)
Dockerfile
.gitlab-ci.yml
```

## Docker image

The image contains everything the portal needs: Python, Java 21, the MassBank validator
(v1.3.0, downloaded during the build and checked against its SHA-256) and the SPLASH
helper, which is compiled during the build.

GitLab CI builds the image on every push, runs a few quick tests on it (Java version,
validator found, SPLASH result for a known peak list) and publishes it to the GitLab
registry:

```
registry.gitlab.com/uniluxembourg/lcsb/eci/massbank-submission-portal
```

GitHub Actions also builds and smoke-tests the image on every branch push, then publishes
it to GitHub Container Registry (GHCR). The `main` branch is published as `latest`; each
other branch is published under its branch name (slashes and other invalid tag characters
are replaced, with a short hash added to keep the result unique):

```text
ghcr.io/meier-rene/massbank-submission-portal:latest
ghcr.io/meier-rene/massbank-submission-portal:vm-integration-demo
```

The GHCR package may need to be made public in the repository owner's package settings
before it can be pulled anonymously.

Each build gets the commit ID as tag, plus the branch name. Git tags become image tags
too, so a release is just:

```bash
git tag v1.0.0
git push --tags
```

For anything beyond testing, use such a version tag in the values file and not a
branch name, otherwise a restart can pull a different build.

## Installing next to MassBank

This assumes MassBank is already running in the namespace `massbank` (release name
`massbank`) with HTTPS working.

You also need a GitHub OAuth app for the portal. In the app settings, use
`https://<host>/MassBank` as homepage and
`https://<host>/MassBank-submit/auth/github/callback` as redirect URI.

### Secrets

The portal needs two secrets. `postgres-pw` is already there from the MassBank install.

```bash
# password for the portal's own database user
kubectl -n massbank create secret generic submission-portal-db \
  --from-file=password=<(printf %s "$(openssl rand -hex 24)")
```

The second one holds the GitHub app details and two generated keys. It's easiest to put
this in a small script and run it, so the GitHub values aren't shown on screen:

```bash
#!/bin/bash
read -rsp "GitHub Client ID: " cid; echo
read -rsp "GitHub Client secret: " csec; echo
kubectl -n massbank create secret generic submission-portal-secrets \
  --from-file=github-client-id=<(printf %s "$cid") \
  --from-file=github-client-secret=<(printf %s "$csec") \
  --from-file=session-secret=<(printf %s "$(openssl rand -hex 32)") \
  --from-file=token-encryption-key=<(printf %s "$(openssl rand -base64 32 | tr '+/' '-_')")
```

### Values file

Only the settings that differ from the defaults go in here. Something like:

```yaml
host: massbank.example.org
pathPrefix: MassBank

database:
  host: massbank-postgres     # the Postgres service of the MassBank release

github:
  prTargetOwner: MassBank
  prTargetRepo: MassBank-data
  prTargetBaseBranch: dev

image:
  tag: v1.0.0

ingress:
  className: nginx            # whatever ingress class your cluster uses
```

All available settings are in `charts/massbank-submission-portal/values.yaml`.
Our test values are in `deploy/eci/portal-eci-values.yaml`.

### Install

```bash
helm install massbank-submission-portal ./charts/massbank-submission-portal \
  -n massbank -f portal-values.yaml
```

To see if it came up:

```bash
kubectl -n massbank get pods -l app.kubernetes.io/name=massbank-submission-portal
```

Before the portal starts, a small setup step creates the database and the database user
if they don't exist yet. You can look at what it did with:

```bash
kubectl -n massbank logs deploy/massbank-submission-portal -c massbank-submission-portal-db-setup
```

If you'd rather have the portal use MassBank's own database user, set
`database.dedicatedUser: false`. You can switch between the two later, the data stays.

Migrations run automatically when the portal starts, so an upgrade is just
`helm upgrade` with the same command. During an upgrade the portal is down for a few
seconds, since its storage volume can only be attached to one pod at a time.

### The Submit page

For the Submit menu item to show up, the MassBank website has to include the Submit
page. In our test setup we use a frontend image built from the MassBank3 fork. Once the
page is part of MassBank itself, this would just be a setting in MassBank's values file.

## Settings

The Helm chart sets these for you. For local development they go into `.env`.

| Variable | What it's for |
|---|---|
| `DATABASE_URL` | Database connection. The chart uses `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER` and `DB_PASSWORD` instead. |
| `ROOT_PATH` | URL prefix, e.g. `/MassBank-submit` |
| `APP_BASE_URL` | Public URL of the portal, used for the GitHub login |
| `POST_LOGIN_REDIRECT` | Page users get sent to after login, e.g. `/MassBank/submit` |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | From the GitHub OAuth app |
| `SESSION_SECRET` | Used to sign the session cookie |
| `TOKEN_ENCRYPTION_KEY` | Used to encrypt the users' GitHub tokens. The portal won't start without it. |
| `HTTPS_ONLY` | `true`, unless you test over plain http |
| `PR_TARGET_OWNER`, `PR_TARGET_REPO`, `PR_TARGET_BASE_BRANCH` | Where the pull requests go |
| `RUNTIME_DIR` | Where uploads and git checkouts are stored |
| `TOOLS_DIR` | Where the validator and the SPLASH helper are |

Careful with `PR_TARGET_OWNER`: if it's not set, it falls back to `MassBank`. When
testing, set it to your own fork of MassBank-data. You can check the value in a running
portal with:

```bash
kubectl -n massbank exec deploy/massbank-submission-portal -c massbank-submission-portal -- \
  python -c "from app.config import PR_TARGET_OWNER as o, PR_TARGET_REPO as r; print(f'{o}/{r}')"
```

## Running it locally

You need Python 3.14, uv, PostgreSQL, Java 21 (JDK) and git.

```bash
git clone <repo-url>
cd massbank-submission-portal
uv sync
```

The validator and the SPLASH helper go into `runtime/tools`:

```bash
mkdir -p runtime/tools && cd runtime/tools
curl -LO https://github.com/MassBank/MassBank-cli-tools/releases/download/v1.3.0/MassBank-cli-tools-v1.3.0.zip
unzip MassBank-cli-tools-v1.3.0.zip && rm MassBank-cli-tools-v1.3.0.zip
mkdir -p splash-helper
cp ../../tools/splash-helper/SplashGenerator.java splash-helper/
javac --release 21 -cp MassBank-cli-tools/lib/Validator.jar -d splash-helper splash-helper/SplashGenerator.java
cd ../..
```

Then fill in `.env` (start from `.env.example`, and don't commit it), create the tables
and start the app:

```bash
uv run alembic upgrade head
uv run uvicorn app.main:application --reload
```

The portal is then at http://localhost:8000.

The upload form's shared metadata takes precedence over matching CSV values when
records are generated; blank optional form fields fall back to the CSV. The form
contains authors, license, contributor, copyright, publication, project,
contact email, submission notes and optional chromatography defaults.
For chromatography, non-empty CSV values take precedence over the form defaults,
independently for each field and record; absent or blank CSV values use the defaults.
The defaults cover column name (`chromatography_column_name` in the CSV),
`flow_gradient`, `flow_rate`, `solvent_a` and `solvent_b`. Retention time remains
per-record CSV data. Instrument, ionization and fragmentation are read exclusively
from each CSV row, even for submissions with legacy shared instrument values.
Existing database values are retained. Submission
notes are kept with the submission and included in its pull request and ZIP README.
Existing generated records are not updated automatically; start a new submission to
generate them again. Values previously discarded by the form must be entered again.

CSV requirements follow the [MassBank record format](https://github.com/MassBank/MassBank-documentation/blob/dev/MassBankRecordFormat.md)
for the fields supported by this portal:

- Required per-row columns: `accession`, `name`, `ms_type`,
  `ms_ion_mode`, `instrument`, `instrument_type`, and `peaks`.
- Each row must contain either `smiles` or `inchi` (or both). The other column
  and `inchikey` may be absent or blank. RDKit calculates the missing identifiers
  locally, preserving specified stereochemistry, and inserts them into generated
  records without modifying the uploaded CSV. Invalid structures, conflicting
  SMILES/InChI pairs and mismatched supplied InChIKeys fail precheck with a row error.
  An InChIKey alone is not sufficient.
- `base_peak_intensity` is additionally required for relative-intensity calculation.
  Formula and exact mass use PubChem when available, otherwise they are calculated
  locally from the structure. PubChem lookup still sends the derived InChIKey
  to PubChem for formula, exact mass and synonyms; structure conversion itself
  requires no network access.
- Authors and license are required record metadata
  supplied by the upload form; their CSV columns are optional fallbacks.
- Collision energy, precursor m/z, precursor adduct, ionization, fragmentation and
  chromatography columns are optional in the CSV.
- Record title, date, SPLASH and peak count are generated, not CSV inputs.
- `compound_class` follows the optional classification in the specification's
  summary table; section 2.2.2 inconsistently calls it mandatory.

Passing the CSV precheck does not replace validation of the generated MassBank records.

The existing CSV download buttons on the About and upload pages provide a
[two-record example](app/static/templates/massbank_submission_template.csv), adapted
from the Naringenin and Serine test records by Boettcher C, Institute of Plant
Biochemistry, Halle, Germany (CC BY-SA). Use those authors and license in the form
when testing, since form metadata takes precedence. The example uses short IDs
`EXAMPLE001` and `EXAMPLE002`, prefixed with the contributor entered in the form.
Use a test fork rather than submitting these examples to MassBank.
The first example supplies only SMILES, the second only InChI.

## Security

A few things that were changed or added during the test setup:

- GitHub tokens are kept on the server, encrypted, and not in the browser cookie.
  They're deleted on logout, and a login lasts 8 hours.
- The portal only asks GitHub for `read:user` and `public_repo`.
- Users can only see and change their own submissions.
- File names, contributor names and accessions are checked, so nothing can be written
  outside the folder it belongs in.
- Git gets the token only for the command that needs it, it isn't written to disk.

## Backups

If this runs in production, these are the things worth backing up: the `submissions`
database, the uploaded files on the portal's volume (`/app/runtime/uploads`) and the two
secrets. 

## Things we ran into on k3s

- k3s comes with Traefik, so we use `ingress.className: traefik`. MassBank's charts
  default to nginx, but ingress-nginx was retired in March 2026 and doesn't get security
  updates anymore.
- MassBank's data chart needs a `ReadWriteMany` volume, which k3s' default storage
  doesn't support. On our single-node VM we created a `hostPath` volume for it by hand.
  We also had to set `massbank-data.persistence.storageClass` explicitly, otherwise
  `helm upgrade` fails because it tries to change the storage class.
- The VM's disk monitoring (check_disk) complained about Kubernetes' internal mounts
  under `/var/lib/kubelet`. Those need to be excluded in the monitoring.

