import numpy as np


class HardwareSensorModel:
    """
    Модель носимого/настольного датчика учебной активности и биометрии студента.
    Имитирует аналоговый сигнал: сумма гармоник + дрейф нуля + ВЧ-помеха + гауссов шум.
    """

    def __init__(self, amplitudes=(1.0, 0.5, 0.25), frequencies=(0.1, 0.1, 0.4),
                 noise_level=0.04, drift_rate=0.008, hf_freq=15.0, hf_amp=0.08):
        self.amplitudes = amplitudes
        self.frequencies = frequencies
        self.noise_level = noise_level
        self.drift_rate = drift_rate
        self.hf_freq = hf_freq
        self.hf_amp = hf_amp

    def clean_signal(self, t):
        """Идеальный полезный сигнал без шума и помех."""
        sig = np.zeros_like(t)
        for a, f in zip(self.amplitudes, self.frequencies):
            sig += a * np.sin(2 * np.pi * f * t)
        return sig

    def read_signal(self, duration=10.0, dt=0.001, seed=42):
        """
        Чтение аналогового сигнала с датчика.
        dt = 0.001 с соответствует частоте опроса 1000 Гц.
        """
        rng = np.random.default_rng(seed)
        t = np.arange(0, duration, dt)
        clean = self.clean_signal(t)
        drift = self.drift_rate * t
        hf = self.hf_amp * np.sin(2 * np.pi * self.hf_freq * t)
        noise = rng.normal(0, self.noise_level, len(t))
        analog = clean + drift + hf + noise
        return t, analog, clean, drift + hf + noise


def adc_quantize(volts, vref=4.096, bits=12, v_bias=2.048):
    """
    Модель 12-битного униполярного АЦП с двухполярным входом через смещение v_bias.
    Vref = 4.096 В, 2^12 = 4096 уровней, LSB = 1.000 мВ.
    """
    levels = 2 ** bits
    lsb = vref / levels
    v_in = volts + v_bias
    clipped = np.clip(v_in, 0.0, vref)
    sat_count = int(np.sum((v_in < 0.0) | (v_in > vref)))
    codes = np.round(clipped / lsb).astype(np.int32)
    quantized_volts = codes * lsb - v_bias
    return codes, quantized_volts, lsb, sat_count


def discretize_and_quantize(analog, original_dt=0.001, target_dt=0.01,
                            bits=12, vref=4.096, v_bias=2.048):
    """
    Дискретизация (прореживание) 1000 Гц -> 100 Гц и квантование АЦП.
    """
    step = int(round(target_dt / original_dt))
    discrete = analog[::step]
    t_discrete = np.arange(len(discrete)) * target_dt
    codes, quantized, lsb, sat_count = adc_quantize(
        discrete, vref=vref, bits=bits, v_bias=v_bias
    )
    return t_discrete, discrete, codes, quantized, lsb, sat_count, step