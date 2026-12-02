import sys


def info(message: str) -> None:
    # 標準出力は MCP の通信路なので、途中経過は必ず標準エラーに出す
    print(message, file=sys.stderr, flush=True)
