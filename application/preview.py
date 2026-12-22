"""Raman M2: immutable preview inputs and outputs. No persisted results."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace

import numpy as np

from core.models import Spectrum
from core.normalization import normalize_spectrum, NORMALIZATION_MAXIMUM
from core.processing import process_spectrum
from core.raman_config import ProcessingConfig, RamanConfig


@dataclass(frozen=True)
class Recipe:
    enabled: bool = False
    lam: float = ProcessingConfig().baseline_lambda
    p: float = ProcessingConfig().baseline_p
    clip: bool = False
    method: str = "asls"
    smoothing: str = "none"
    window: int = 11
    x_min: float | None = None
    x_max: float | None = None

    @property
    def cropped(self):
        return self.x_min is not None or self.x_max is not None

    def retained(self, x):
        if not self.cropped:
            return slice(None)
        for bound in (self.x_min, self.x_max):
            if bound is not None and (type(bound) not in (float,int) or not np.isfinite(bound)):
                raise ValueError("切割上下限必須是有限數值")
        if self.x_min is not None and self.x_max is not None and self.x_min >= self.x_max:
            raise ValueError("切割下限必須小於上限")
        start = 0 if self.x_min is None else int(x.searchsorted(self.x_min))
        end = len(x) if self.x_max is None else int(x.searchsorted(self.x_max, side="right"))
        if end-start < 2:
            raise ValueError("切割後至少要保留兩個資料點")
        return slice(start,end)

    def config(self):
        cfg = RamanConfig()
        cfg.processing = replace(
            cfg.processing, normalize_by_time=False, smoothing_enabled=self.smoothing != "none",
            smoothing_method="simple" if self.smoothing == "none" else self.smoothing,
            smoothing_window_mode="points", smoothing_window_points=self.window,
            baseline_method=self.method, baseline_enabled=self.enabled,
            x_min=self.x_min, x_max=self.x_max,
            baseline_lambda=self.lam, baseline_p=self.p,
            clip_negative_corrected=self.clip and self.enabled)
        return cfg


@dataclass(frozen=True)
class State:
    recipes: tuple[Recipe, ...] = ()
    normalized: bool = False

    def edit(self, targets, **fields):
        recipes = list(self.recipes)
        for index in targets:
            recipes[index] = replace(recipes[index], **fields)
        return replace(self, recipes=tuple(recipes))

    def extend(self, size):
        return replace(self, recipes=self.recipes + (Recipe(),) * (size-len(self.recipes)))


@dataclass(frozen=True, eq=False)
class Preview:
    recipe: Recipe
    intensity: np.ndarray
    baseline: np.ndarray | None = None
    relative: np.ndarray | None = None
    divisor: float | None = None
    despiked: np.ndarray | None = None
    smoothed: np.ndarray | None = None
    unclipped: np.ndarray | None = None

    def xy(self, source):
        keep = self.recipe.retained(source.x_raw)
        return source.x_raw[keep], source.y_raw[keep]

    def y(self, normalized):
        if normalized and self.relative is None:
            raise ValueError("這筆資料尚未完成歸一化")
        return self.relative if normalized else self.intensity


def evaluate(source, recipe, normalized, previous):
    keep = recipe.retained(source.x_raw)
    if recipe == previous.recipe:
        result = previous
    elif recipe.enabled or recipe.smoothing != "none":
        # process_spectrum writes into the passed Spectrum; never share it with the GUI.
        isolated = Spectrum(deepcopy(source.metadata), source.x_raw.copy(), source.y_raw.copy())
        frame = process_spectrum(isolated, recipe.config()).processed_data
        result = Preview(recipe, frame["corrected"].to_numpy(copy=True),
                         frame["background"].to_numpy(copy=True) if recipe.enabled else None,
                         despiked=frame["despiked"].to_numpy(copy=True) if recipe.smoothing=="percentile_savgol" else None,
                         smoothed=frame["smoothed"].to_numpy(copy=True) if recipe.smoothing!="none" else None,
                         unclipped=(frame["smoothed"]-frame["background"]).to_numpy(copy=True)
                                   if recipe.enabled and recipe.clip else None)
    else:
        result = Preview(recipe, source.y_raw[keep])
    if len(result.intensity) != len(source.x_raw[keep]):
        raise ValueError("切割結果與原始座標長度不符")
    if normalized and result.relative is None:
        relative, divisor = normalize_spectrum(source.x_raw[keep], result.intensity,
                                               NORMALIZATION_MAXIMUM)
        result = replace(result, relative=relative, divisor=divisor)
    for values in (result.intensity, result.baseline, result.relative, result.despiked, result.smoothed, result.unclipped):
        if values is not None:
            if not np.isfinite(values).all():
                raise ValueError("處理結果包含無效數值")
            values.setflags(write=False)
    return result
