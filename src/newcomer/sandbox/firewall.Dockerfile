# A tiny helper that adds firewall rules to a sandbox's network from outside.
# Kept apart from the sandbox image, so newcomers don't get an extra tool.
FROM alpine:3.23@sha256:469c9ea410b9215eaee7976ba6c0639039b444be8e5d638f7abbada189971eb2
RUN apk add --no-cache nftables
