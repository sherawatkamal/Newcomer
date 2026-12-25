# Newcomer website

The public site for Newcomer: one static page built with React, TypeScript, Vite and Tailwind CSS.
It has no backend, loads nothing from other servers, and runs no Docker and no model.

## Develop

Needs Node 22.12 or newer.

```sh
cd website
npm ci
npm run dev        # with live reload
```

Before a change is done:

```sh
npm run lint
npm run typecheck
npm test
npm run build      # into dist/, type check included
npm run preview    # serves dist/
```

## What to edit

| To change | Edit |
|---|---|
| Numbers, evaluation runs, limitations | `src/config/metrics.ts` |
| Features and how far along each is | `src/config/features.ts` |
| Planned command, PyPI status, license and contributing files | `src/config/site.ts` |
| The investigation in the demo and the preview | `src/data/sample-investigation.json` |
| Colors and fonts | `src/index.css` |

Every number needs a `scope` that says what it is about. The status of a part also appears in
`src/sections/Architecture.tsx`, and the install steps are in `src/sections/Install.tsx`.

GitHub links appear only if `VITE_GITHUB_URL` is set to `https://github.com/OWNER/REPO` for the build.
Without it, the site says that the repository isn't public yet.

## The demo's investigation file

`InvestigationReplay` shows any file that `parseTrace()` in `src/lib/trace.ts` accepts. That file
defines the format, and a mistake stops the tests and the page with a message that names the field.

The current file is a sample written by hand. Outcomes and statuses have the same names as in Newcomer's
own records, but it isn't the format of `newcomer investigate --show ID --json`, so a real run
must be converted first. Then set `kind` to `recorded` and rewrite `notice`. Check it for secrets and
private paths, because everything in it becomes public.

## Reuse in the local dashboard

These parts know nothing about the site around them, so the planned dashboard can use them too:

- `src/index.css`: colors and fonts as Tailwind theme variables, with the meaning of each color
- `src/components/investigation.tsx`: hypotheses, container timeline, experiments, diff and checks
- `src/components/InvestigationReplay.tsx` and `useReplay.ts`: the replay
- `src/lib/trace.ts`: the format, its validation, and what is known at each moment
- `Logo` in `src/components/ui.tsx`

## Deploy to GitHub Pages

Nothing deploys by itself. `.github/workflows/website.yml` only checks pull requests.

1. In the repository's settings, under Pages, set the source to **GitHub Actions**.
2. Get this folder and the workflow onto `main`.
3. Under Actions, choose **Website**, then **Run workflow** on `main`, and tick **Publish to GitHub Pages**.

Asset addresses are relative, so the same build works at `OWNER.github.io/REPO/` and on a domain of its own.
The workflow sets `VITE_GITHUB_URL` from the repository it runs in: make the repository public first, or
those links won't open for visitors.
