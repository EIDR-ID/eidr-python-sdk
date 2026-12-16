<!-- INCLUDE FRAGMENT: inc-install-commands
     Single source of truth for install commands and extras.
     Included by: install-the-sdk, quick-start-python-dev,
     your-first-resolve, and the mirror articles. -->

Install from PyPI with pip. Choose the extras you need:

```bash
pip install eidr                 # codec + records + IDs (no network calls)
pip install 'eidr[client]'       # adds the HTTP client (resolve, query, writes, mirror feed)
pip install 'eidr[aws]'          # adds AWS Secrets Manager credential source
pip install 'eidr[digital]'      # adds the typed Digital sub-model
pip install 'eidr[trust]'        # system trust for TLS (SDK 1.4.0 and later)
pip install 'eidr[client,aws]'   # combine extras as needed
```

| Extra | Adds | Needed for |
|-------|------|-----------|
| *(none)* | Codec, typed records, ID tools | Offline XML/JSON work, file-based pipelines |
| `client` | `httpx`-based HTTP client | Any registry call: resolve, query, write, and the mirror feed |
| `aws` | AWS Secrets Manager loader | Loading credentials from AWS |
| `digital` | Typed `Digital` sub-model (pydantic) | Working with Manifestation audio/video/subtitle tracks |
| `trust` | `truststore` (since 1.4.0) | Networks that inspect TLS; see [Troubleshooting](troubleshooting) |

Requires Python 3.11 or newer. The quotes around `'eidr[client]'` are
needed in most shells because square brackets are otherwise
interpreted by the shell.
