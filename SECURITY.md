# Security

## Report a problem

Please don't open a public issue. Use **Security > Report a vulnerability** in
[the repository](https://github.com/sherawatkamal/Newcomer/security/advisories/new), which only the maintainer can read. Say what
you did, what happened, and the output of `newcomer doctor`. Remove keys, and code that you may not share.

Newcomer is an alpha kept by one person, so there is no promised time for an answer. Only the newest version gets fixes.

## What Newcomer protects

It runs code that you may not have read, and shows it to a model that can be tricked by it.

- The project's code runs only in Docker containers: no host folders, no Docker socket, none of your environment
  variables, no extra privileges, and limits for memory, processors, processes and disk.
- Containers can't reach your computer's own services or your local network.
- Commands and edits that a model writes are never run or applied on your computer. You get a patch, and apply it.
- Tests, their settings and CI files are protected from a repair, and only code outside the model decides about results.
- Newcomer talks only to a model server on your own computer, and refuses models that Ollama runs in its cloud.

Something that breaks one of these is a security problem. Please report it.

The sample projects in `fixtures/` and `fixtures-investigate/` are broken on purpose, and some name old packages with known
problems. They are not part of the package, and run only in containers.

## What it doesn't protect

- **Containers are not a perfect boundary.** Don't run code that you believe is hostile.
- **Containers have internet access**, to install packages. Code in the project can send the project's files out.
- **Results can be wrong.** Tests can miss mistakes, and a project can print misleading output on purpose. A patch marked
  `verified` still needs to be read.
- Newcomer hides what looks like a secret in reports, but can miss some. Patches are not changed, because that would
  break them. Look before you share either.
- It can't check what your model server does with what it gets.
- `~/.newcomer/` holds output and code of your projects. Anyone who can read your files can read it.
