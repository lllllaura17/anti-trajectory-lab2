class Preprocessor:
    """Блок предварительной обработки: EMA и FIR-фильтр."""

    def __init__(self, n_ema: int = 10, fir_coeffs=(0.1, 0.2, 0.4, 0.2, 0.1)):
        self.alpha = 2.0 / (1.0 + n_ema)
        self.fir_coeffs = fir_coeffs
        self.prev_ema = None

    def ema(self, x: float) -> float:
        if self.prev_ema is None:
            self.prev_ema = x
        else:
            self.prev_ema = x * self.alpha + self.prev_ema * (1.0 - self.alpha)
        return self.prev_ema

    def fir(self, history) -> float:
        vals = list(history)
        acc = 0.0
        for j, b in enumerate(self.fir_coeffs):
            idx = len(vals) - 1 - j
            if idx >= 0:
                acc += vals[idx] * b
        return acc