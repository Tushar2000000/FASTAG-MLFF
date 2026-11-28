# Tests

All tests run locally. **Never point `DATABASE_URL` at production.**

## 1. Fast unit tests (no models, no database)

```
pip install -r requirements-dev.txt rapidfuzz
pytest
```

Covers plate-text normalization, the confidence decision rule, and the video
job manager (duplicates, restarts, interruptions, limits, cleanup safety).

## 2. Integration tests (real models, local Postgres, production image)

Uses the exact production image so dependencies match, with this checkout
mounted over `/app` and a throwaway local Postgres:

```
docker network create fastag-test
docker run -d --name fastag-test-db --network fastag-test \
  -e POSTGRES_DB=fastag_mlff -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=postgres postgres:16

docker run --rm --network fastag-test --memory=1500m \
  -e RUN_INTEGRATION=1 \
  -e DATABASE_URL=postgresql://postgres:postgres@fastag-test-db:5432/fastag_mlff \
  -v "$PWD":/app -w /app \
  -v fastag-test-easyocr:/root/.EasyOCR -v fastag-test-paddle:/root/.paddleocr \
  ghcr.io/tushar2000000/fastag-mlff:latest \
  sh -c "pip install -q pytest && pytest -v tests/integration"

docker rm -f fastag-test-db && docker network rm fastag-test
```

Per-scenario timings and peak memory are written to
`tests/integration/results.json`.

## 3. OCR accuracy benchmark

`tests/benchmarks/ocr_labels.csv` lists labelled images from the public
"Number Plate Number Identification Dataset" (Zenodo record 13954136,
CC BY 4.0, Bapatla, Andhra Pradesh). The images are not stored in this
repository; download the dataset and pass its `images/` folder as
`--images-root`. See the docstring in `tests/benchmarks/ocr_benchmark.py`.
