.PHONY: run

# valores padrão
INPUT_FILE = ./data/GivenWhenThenVerifiedLite.jsonl

OUTPUT_FILE_SMALL = ./out/small.json
OUTPUT_FILE_MEDIUM = ./out/medium.json
OUTPUT_FILE_LARGE = ./out/large.json
OUTPUT_FILE_ALL = ./out/all-ruby.json

TIMEOUT_MS = 300000 # 300 segundos ou 5 mins
TEST_TIMEOUT_MS = 10800000 # 3 horas 

small:
	python3 -B src/main.py --input-file $(INPUT_FILE) --output-file $(OUTPUT_FILE_SMALL) --test-timeout-ms $(TEST_TIMEOUT_MS) --timeout-ms $(TIMEOUT_MS) --model-size small

medium:
	python3 -B src/main.py --input-file $(INPUT_FILE) --output-file $(OUTPUT_FILE_MEDIUM) --timeout-ms $(TIMEOUT_MS) --model-size medium

large:
	python3 -B src/main.py --input-file $(INPUT_FILE) --output-file $(OUTPUT_FILE_LARGE) --timeout-ms $(TIMEOUT_MS) --model-size large

all:
	python3 -B src/main.py --input-file $(INPUT_FILE) --output-file $(OUTPUT_FILE_ALL) --timeout-ms $(TIMEOUT_MS) --model-size all
	
doctor:
	python3 -B src/main.py --doctor

clear:
	find . -type d -name "__pycache__" -exec rm -r {} +

csv:
	python3 -B scripts/json_to_csv_consolidated.py ./out/all.json ./out/baseline.csv