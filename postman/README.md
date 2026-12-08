# API tests (Postman + Newman)

`vinted-listing-assistant.postman_collection.json` holds regression tests for the FastAPI service. Import it and `local.postman_environment.json` into Postman to run requests by hand, or run the whole suite:

```bash
pip install -e .
python postman/run_api_tests.py             # regression suite, also run by GitHub Actions
python postman/run_api_tests.py --defects   # known defects, expected to fail until fixed
```

The runner needs Node.js (it uses a global `newman` or falls back to `npx newman@6`). It starts throwaway servers on ports 8100 and 8101 with `OPENAI_API_KEY` blank, so the app returns its stub text and no paid call is made. JUnit reports go to `postman/results/`.

| Folder | What it checks |
|---|---|
| Health and UI | Health, browser UI, docs disabled, security headers |
| Generate description | Upload and URL inputs, title fallback, SSRF guards, file type, title and tag limits |
| Upload | Stored file naming, no server paths in responses (DEF-16, fixed), missing files, non-images, the 5-file limit |
| Remote access | Token required off localhost; Bearer and `X-API-Key` both accepted |
| Rate limiting | 2 generations allowed, the 3rd gets 429 with `Retry-After` |
| Known defects | DEF-17, see the [defect log](https://github.com/Pjekpo/Coach4Improvement/blob/main/docs/DEFECTS.md) |
