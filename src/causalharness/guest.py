"""Executed only inside the WASI guest. Expected answers stay on the host."""

import contextlib
import json
import sys


# A generated function may write a lot. Do not accumulate redirected output.
class Sink:
    def write(self, text):
        return len(text)

    def flush(self):
        pass


def main():
    if sys.platform != "wasi":
        raise RuntimeError("The guest must only run inside WASI")
    source, entry, inputs = json.loads(sys.argv[1])
    results = []
    scope = {"__name__": "candidate"}
    with contextlib.redirect_stdout(Sink()), contextlib.redirect_stderr(Sink()):
        try:
            exec(compile(source, "<candidate>", "exec"), scope)
            function = scope[entry]
        except BaseException as error:
            results = [{"error": type(error).__name__}] * len(inputs)
        else:
            for args in inputs:
                try:
                    value = function(*args)
                    # Snapshot mutable results before the next call.
                    results.append({"value": json.loads(json.dumps(value, allow_nan=False))})
                except BaseException as error:
                    results.append({"error": type(error).__name__})
    print(json.dumps(results, ensure_ascii=True, allow_nan=False))


if __name__ == "__main__":
    main()
