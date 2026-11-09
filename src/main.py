import argparse
from typing import Literal
from dotenv import load_dotenv

# Carregar variáveis de ambiente do arquivo .env
load_dotenv()

from core.doctor import run_doctor
from core.dataset import process_dataset
from models.models_config import (
    GEMINI_MODELS,
    LARGE_MODELS,
    MEDIUM_MODELS,
    OPENROUTER_MODELS,
    SMALL_MODELS,
)

ModelSize = Literal["small", "medium", "large", "all"]
ProviderSelection = Literal["all", "ollama", "gemini", "openrouter", "openai", "claude"]


def get_models_by_size(size: ModelSize):
    if size == "small":
        return SMALL_MODELS
    if size == "medium":
        return MEDIUM_MODELS
    if size == "large":
        return LARGE_MODELS
    if size == "all":
        return SMALL_MODELS + MEDIUM_MODELS + LARGE_MODELS + GEMINI_MODELS + OPENROUTER_MODELS
    raise ValueError(f"Tamanho de modelo inválido: {size}")


def filter_models_by_provider(models, provider: ProviderSelection):
    if provider == "all":
        return models
    return [model for model in models if model.provider == provider]


def main():
    parser = argparse.ArgumentParser(
        description="Processar dataset com diferentes modelos/prompt templates"
    )
    parser.add_argument("--input-file", help="Caminho do arquivo JSON/JSONL de entrada")
    parser.add_argument("--output-file", help="Caminho do arquivo JSON de saída")
    parser.add_argument(
        "--model-size",
        type=str,
        choices=["small", "medium", "large", "all"],
        default="all",
        help="Tamanho dos modelos a serem executados (padrão: all)"
    )
    parser.add_argument(
        "--max-entries",
        type=int,
        default=None,
        help="Número máximo de entradas para processar (padrão: todas)"
    )
    parser.add_argument(
        "--language",
        type=str,
        default=None,
        help=(
            "Filtra as entradas pelo campo language "
            "(ex.: ruby, java, nodejs ou ruby,nodejs). "
            "Se omitido, processa todas"
        )
    )
    parser.add_argument(
        "--provider",
        type=str,
        choices=["all", "ollama", "gemini", "openrouter", "openai", "claude"],
        default="all",
        help="Filtra a execução para um provider específico (padrão: all)"
    )
    parser.add_argument(
        "--timeout-ms",
        type=int,
        default=300000,
        help="Timeout em milissegundos para cada chamada LLM (padrão: 300000ms = 5min)"
    )
    parser.add_argument(
        "--test-timeout-ms",
        type=int,
        default=300000,
        help="Timeout em milissegundos para execução dos comandos de teste (padrão: 300000ms = 5min)"
    )
    parser.add_argument(
        "--no-run-tests",
        action="store_false",
        dest="run_tests",
        help="Desativa execução dos comandos de teste após cada saída gerada"
    )
    parser.add_argument(
        "--no-docker-prune-after-snapshot",
        action="store_false",
        dest="docker_prune_after_snapshot",
        help="Desativa o cleanup Docker agressivo executado entre snapshots"
    )
    
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="Executa verificações de ambiente (providers/modelos configurados e paths dos repositórios)"
    )
    parser.add_argument(
        "--doctor-sample-size",
        type=int,
        default=100,
        help="Quantidade máxima de entradas do dataset para checar paths no doctor"
    )

    args = parser.parse_args()

    selected_models = filter_models_by_provider(get_models_by_size(args.model_size), args.provider)
    if not selected_models:
        parser.error(
            f"Nenhum modelo configurado para provider={args.provider} com model-size={args.model_size}"
        )

    if args.doctor:
        result = run_doctor(
            input_file=args.input_file,
            selected_models=selected_models,
            sample_size=args.doctor_sample_size,
        )

        print("Doctor result:")
        print(f"  - Dataset used: {result.get('dataset_used') or 'none'}")
        print(f"  - Overall: {'OK' if result['ok'] else 'FAIL'}")
        print(f"  - Models OK: {result['models'].get('ok')}")
        print(f"  - Missing models: {len(result['models'].get('missing', []))}")
        print(f"  - Paths OK: {result['paths'].get('ok')}")
        print(f"  - Paths checked: {result['paths'].get('checked', 0)}")
        print(f"  - Missing paths: {len(result['paths'].get('missing', []))}")

        if result['models'].get('missing'):
            print("\nMissing models:")
            for m in result['models']['missing']:
                print(f"  * {m}")

        if result['paths'].get('missing'):
            print("\nMissing repository paths (sample):")
            for item in result['paths']['missing'][:20]:
                print(f"  * [{item['index']}] {item['repository']} -> {item['repo_path']}")

        raise SystemExit(0 if result["ok"] else 1)

    if not args.input_file or not args.output_file:
        parser.error("--input-file e --output-file são obrigatórios (exceto no modo --doctor)")

    print("Iniciando processamento com:")
    print(f"  - Arquivo de entrada: {args.input_file}")
    print(f"  - Arquivo de saída: {args.output_file}")
    print(f"  - Tamanho dos modelos: {args.model_size}")
    print(f"  - Filtro de language: {args.language or 'todos'}")
    print(f"  - Provider: {args.provider}")
    print(f"  - Modelos selecionados: {len(selected_models)}")
    for model in selected_models:
        print(f"    * {model.model_name} (think={model.think})")
    print(f"  - Timeout LLM: {args.timeout_ms}ms")
    print(f"  - Executar testes por saída: {args.run_tests}")
    print(f"  - Timeout de testes: {args.test_timeout_ms}ms")
    print(f"  - Docker cleanup por snapshot: {args.docker_prune_after_snapshot}")
    print("  - Modo: SEQUENCIAL")
    print("  - Métricas: TTFT, tokens, throughput, qualidade, eval, testes")
    
    # Usar processador sequencial (paralelização desabilitada)
    process_dataset(
        input_file=args.input_file,
        output_file=args.output_file,
        max_entries=args.max_entries,
        language_filter=args.language,
        timeout_ms=args.timeout_ms,
        selected_models=selected_models,
        run_tests=args.run_tests,
        test_timeout_ms=args.test_timeout_ms,
        docker_prune_after_snapshot=args.docker_prune_after_snapshot,
    )

    print("\nFinish!")


if __name__ == "__main__":
    main()
