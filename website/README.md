# Newcomer website

The public site for Newcomer: a few static pages built with React, TypeScript, Vite and Tailwind CSS.
It has no backend, loads nothing from other servers, and runs no Docker and no model.

## Develop

Needs Node 22.18 or newer.

```sh
cd website
npm ci
npm run dev        # with live reload, at http://localhost:5173/Newcomer/
```

Before a change is done:

```sh
npm run lint
npm run typecheck
npm test
npm run build      # into dist/, with a type check and a check of all addresses
npm run preview    # serves dist/
```

## What to edit

| To change | Edit |
|---|---|
| Numbers, evaluation runs, limitations | `src/config/metrics.ts` |
| Features and how far along each is | `src/config/features.ts` |
| Version, planned command, PyPI status, license and contributing files | `src/config/site.ts` |
| The sample investigation on the homepage | `src/data/sample-investigation.json` |
| The recorded runs in the playground, and their notices | `record.ts`, then `node record.ts` |
| Changelog | `src/config/changelog.ts` |
| Pages and where they are linked | `src/config/pages.ts` |
| Colors and fonts | `src/index.css` |

Every number needs a `scope` that says what it is about. The status of a part also appears in
`src/sections/Diagram.tsx` and `src/sections/Workflow.tsx`. The full guide is `src/sections/Guide.tsx`, and
its short form on the homepage is `src/sections/QuickStart.tsx`.

Say "intervention-validated diagnosis", not "confirmed cause": a change that removes a failure is evidence,
not proof.

The repository's address, the site's address and the base path are in `src/config/urls.ts`.

The clone command and links to files appear only if `VITE_SOURCE_PUBLISHED` is `true` for the build. The
workflow sets it when the repository is public and contains the engine. Without it, the site says that there
is no source yet. To see that version: `VITE_SOURCE_PUBLISHED=true npm run dev`.

Search engines and link previews get their tags, the sitemap and `robots.txt` from `seo.ts`. Titles and
descriptions are in each page's `index.html`.

## Add a page

Each page is a real file, so GitHub Pages needs no routing. Add one only when its content is ready.

1. Add it to `src/config/pages.ts`. That also puts it in the header or the footer.
2. Copy another page's folder, such as `privacy/`, and change its title, description and script.
3. Add `src/pages/NAME.tsx`, which passes the content to `mount()`.

`npm test` checks that all three fit together. Make links between pages with `useLinks()`, so that they work
under any base path.

## Logo

The logo files, and what each is for, are in `brand/`.

## The demo's investigation file

`InvestigationReplay` shows any file that `parseTrace()` in `src/lib/trace.ts` accepts. That file
defines the format, and a mistake stops the tests and the page with a message that names the field.

`sample-investigation.json` is written by hand, and always labeled as a sample. The other files are real runs, converted from
`docs/demos/` by `record.ts`. Don't edit them: change `record.ts` and run `node record.ts`. The tests fail if they
don't match the records. A `notice` must say what a run doesn't show. A development rerun is not
an independent success. Check a new run for secrets and private paths, because everything in it becomes public.

## Reuse

These parts know nothing about the site around them, so other pages can use them too:

- `src/index.css`: colors and fonts as Tailwind theme variables, with the meaning of each color
- `src/components/investigation.tsx`: hypotheses, container timeline, experiments, diff and checks
- `src/components/InvestigationReplay.tsx` and `useReplay.ts`: the replay
- `src/lib/trace.ts`: the format, its validation, and what is known at each moment
- `src/components/ProductPreview.tsx`: the overview of a finished investigation
- `Logo` in `src/components/ui.tsx`

## Deploy to GitHub Pages

The site belongs at <https://sherawatkamal.github.io/Newcomer/>. Nothing deploys by itself:
`.github/workflows/website.yml` only checks pull requests until someone starts it by hand.

1. Get this folder and the workflow onto `main` on GitHub.
2. In the repository's settings, under Pages, set the source to **GitHub Actions**.
3. Under Actions, choose **Website**, then **Run workflow** on `main`, and tick **Publish to GitHub Pages**.

If the repository gets another name or a domain of its own, change `src/config/urls.ts`. Its base path must
match the repository's name exactly, capital letters included.

The site that is online now is served from the `gh-pages` branch. Changing the source to GitHub Actions takes it over from
there, so keep that branch: it is the way back.

The workflow also puts `THIRD_PARTY_LICENSES.txt` into the site, for the packages and fonts that it contains
(`python -m tools.web_licenses website`, in the root of the repository).

Search engines read `robots.txt` only at the root of a host, so the copy below `/Newcomer/` has no effect
there. Give them the address of `sitemap.xml` directly, for example in Google Search Console.
