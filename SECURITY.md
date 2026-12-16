# Security policy

## Reporting a problem

Please report security problems privately, not in a public issue or pull
request:

- use **Report a vulnerability** on this repository's Security tab, or
- write to <support@eidr.org> with "SDK security" in the subject.

Include the SDK version, what you did, and what happened. Leave out passwords
and other people's data.

This covers the SDK. Report a problem in the EIDR registry itself to
<support@eidr.org>, also privately.

## Supported versions

Fixes go into the newest 1.x release. Please upgrade before reporting.

## Credentials

Never put EIDR credentials in an issue, a test, or a trace you share. The SDK
redacts passwords in the headers and URLs it traces, but not in request or
response bodies.
