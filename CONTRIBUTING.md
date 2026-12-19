# Contributing

Thanks for your interest. Ground rules that keep this project what it is:

1. **Zero dependencies.** Python 3.10+ standard library only.
2. **Loopback only.** No feature may bind to non-loopback addresses.
3. **Official API keys only.** No subscription OAuth reuse, no account
   rotation, no quota-evasion features.
4. **No telemetry, no phone-home.** The dashboard must not load external
   assets. License verification stays offline.
5. **Never log prompt/response content.**

Run the tests before sending a pull request:

```bash
python -m unittest -v test_router
```

New providers are usually just a preset entry in `DEFAULT_CONFIG` plus a
note in the README — as long as they speak the OpenAI chat format with an
official API key.
