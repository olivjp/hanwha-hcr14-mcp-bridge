"""Regressão do modelo cinemático do braço (web/kinematics.js), executado via Node se disponível."""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KIN_JS = ROOT / "web" / "kinematics.js"

_SCRIPT = r"""
const K = require(process.argv[1]);
const M = K.DEFAULT_MODEL, D = Math.PI / 180;
const q0 = K.SEED_DEG.map(v => v * D);
const fkSample = K.pos(K.fk(M, q0).tcp);
const R = K.rotOf(K.fk(M, q0).tcp);
const Rm = K.rotZYX(-179.8, -0.9, -139.6);
const E = K.m3mul(Rm, [[R[0][0], R[1][0], R[2][0]], [R[0][1], R[1][1], R[2][1]], [R[0][2], R[1][2], R[2][2]]]);
const rotErrDeg = Math.hypot(...K.rotvec(E)) / D;
const RT = K.rotZYX(180, 0, 0);
const path = [[390, 0, 36.3], [390, 0, -13.7]];
for (let i = 1; i <= 72; i++) { const a = i * 5 * D; path.push([350 + 40 * Math.cos(a), 40 * Math.sin(a), -13.7]); }
path.push([390, 0, 36.3]);
for (let i = 1; i <= 20; i++) path.push([390 - i * 10, i * 15, 36.3]);
let q = q0.slice(), worstPos = 0, worstJump = 0, fails = 0, first = true;
for (const p of path) {
  const r = K.ik(M, p, RT, q, first ? 120 : 25);
  worstPos = Math.max(worstPos, r.posErr);
  if (!r.ok) fails++;
  const j = Math.max(...r.q.map((v, i) => Math.abs(v - q[i]) / D));
  if (!first) worstJump = Math.max(worstJump, j);
  first = false; q = r.q;
}
const far = K.ik(M, [1700, 0, 200], RT, q, 60);
console.log(JSON.stringify({ fkSample, rotErrDeg, worstPos, worstJump, fails, n: path.length, farOk: far.ok }));
"""


@unittest.skipUnless(shutil.which("node"), "Node.js não instalado")
class TestArmKinematicsJS(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        out = subprocess.run(
            ["node", "-e", _SCRIPT, str(KIN_JS)], capture_output=True, text=True, timeout=60, check=True
        )
        cls.r = json.loads(out.stdout.strip().splitlines()[-1])

    def test_fk_reproduces_real_bench_sample(self) -> None:
        # Juntas lidas no HCR-14 real -> TCP medido (588.4, 781.4, -13.7)
        for got, exp in zip(self.r["fkSample"], [588.4, 781.4, -13.7]):
            self.assertAlmostEqual(got, exp, delta=0.5)
        self.assertLess(self.r["rotErrDeg"], 0.5)

    def test_ik_tracks_bench_path_continuously(self) -> None:
        self.assertEqual(self.r["fails"], 0)
        self.assertLess(self.r["worstPos"], 0.1)
        self.assertLess(self.r["worstJump"], 10.0)  # sem saltos de configuração entre pontos vizinhos

    def test_ik_flags_unreachable_target(self) -> None:
        self.assertFalse(self.r["farOk"])  # 1700 mm > alcance 1425 mm


if __name__ == "__main__":
    unittest.main(verbosity=2)
