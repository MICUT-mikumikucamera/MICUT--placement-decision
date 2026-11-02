"""대화형 뷰어 (matplotlib).

imshow 의 extent 를 (0, W, H, 0) 으로 두어 마우스 좌표 = 연속 이미지 좌표가 되게 한다.
창 크기·확대와 무관하게 floor(xdata), floor(ydata) 가 원본 픽셀 인덱스다.

키: 1 원본 / 2 물체 / 3 후보 / u 마지막 선택 취소 / s 선택 저장
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import coords as C
from .overlay import pick_text, render_candidates, render_objects
from .query import query_pixel
from .scene import Scene


class Viewer:
    def __init__(self, scene: Scene, picks_path: Path, initial_picks: list[dict] | None = None):
        import matplotlib.pyplot as plt

        self.plt = plt
        self.scene = scene
        self.picks_path = picks_path
        w, h = scene.size
        self.layers = {
            "1": ("image", scene.image),
            "2": ("objects", np.asarray(render_objects(scene, legend=False))),
            "3": ("candidates", np.asarray(render_candidates(scene, legend=False))),
        }
        self.fig, self.ax = plt.subplots(figsize=(8, 10))
        self.im = self.ax.imshow(self.layers["3"][1], extent=(0, w, h, 0), interpolation="nearest")
        self.ax.set_xlim(0, w)
        self.ax.set_ylim(h, 0)
        self.ax.format_coord = self._format_coord
        self.artists: list[list] = []
        self.picks: list[dict] = []
        self._set_title("candidates")
        self.fig.canvas.mpl_connect("button_press_event", self.on_click)
        self.fig.canvas.mpl_connect("key_press_event", self.on_key)
        for q in initial_picks or []:
            self._add_pick(q)

    def _set_title(self, name):
        self.ax.set_title(f"layer: {name}   [1 image / 2 objects / 3 candidates / u undo / s save]", fontsize=9)

    def _format_coord(self, x, y):
        u, v = C.image_to_index(x, y)
        q = query_pixel(self.scene, u, v)
        return pick_text(q).replace("\n", " | ")

    def _add_pick(self, q: dict):
        self.picks.append(q)
        print(json.dumps(q, ensure_ascii=False))
        if q["status"] == "OUTSIDE_IMAGE":
            self.artists.append([])
            return
        cu, cv = q["image_coord_center"]
        mk = self.ax.plot([cu], [cv], marker="+", ms=18, mew=2, color="white")[0]
        mk2 = self.ax.plot([cu], [cv], marker="+", ms=18, mew=0.8, color="black")[0]
        txt = self.ax.annotate(f"#{len(self.picks)} " + pick_text(q), (cu, cv), xytext=(10, 10),
                               textcoords="offset points", fontsize=7, color="white", family="monospace",
                               bbox=dict(boxstyle="round", fc="black", alpha=0.75))
        self.artists.append([mk, mk2, txt])

    def on_click(self, ev):
        toolbar = self.fig.canvas.toolbar
        if ev.inaxes is not self.ax or ev.button != 1 or (toolbar is not None and toolbar.mode):
            return  # 확대/이동 도구 사용 중 클릭은 선택으로 취급하지 않음
        u, v = C.image_to_index(ev.xdata, ev.ydata)
        self._add_pick(query_pixel(self.scene, u, v))
        self.fig.canvas.draw_idle()

    def on_key(self, ev):
        if ev.key in self.layers:
            name, arr = self.layers[ev.key]
            self.im.set_data(arr)
            self._set_title(name)
        elif ev.key == "u" and self.picks:
            self.picks.pop()
            for a in self.artists.pop():
                a.remove()
        elif ev.key == "s":
            self.save()
        self.fig.canvas.draw_idle()

    def save(self):
        self.picks_path.parent.mkdir(parents=True, exist_ok=True)
        self.picks_path.write_text(json.dumps(self.picks, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"saved {len(self.picks)} picks → {self.picks_path}")

    def run(self):
        self.plt.show()
        if self.picks:
            self.save()
