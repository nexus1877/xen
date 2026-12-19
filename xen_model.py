import json

import numpy as np


class ModelError(RuntimeError):
    pass


class Xen:
    def __init__(self, path):
        self.path = str(path)
        try:
            z = np.load(self.path, allow_pickle=False)
        except Exception as exc:
            raise ModelError("could not open the checkpoint at " + self.path + ": " + str(exc))
        if "meta" not in z.files:
            raise ModelError("checkpoint " + self.path + " has no meta record")
        try:
            self.meta = json.loads(str(z["meta"]))
        except Exception as exc:
            raise ModelError("checkpoint meta is not valid json: " + str(exc))
        for key in ("chars", "V", "T", "d", "H", "L", "F"):
            if key not in self.meta:
                raise ModelError("checkpoint meta is missing " + key)
        self.chars = self.meta["chars"]
        self.stoi = {c: i for i, c in enumerate(self.chars)}
        self.V = int(self.meta["V"])
        self.T = int(self.meta["T"])
        self.d = int(self.meta["d"])
        self.H = int(self.meta["H"])
        self.L = int(self.meta["L"])
        self.F = int(self.meta["F"])
        self.hd = self.d // self.H
        self.p = {k: np.asarray(z[k], dtype=np.float32) for k in z.files if k != "meta"}
        missing = [k for k in self.required_keys() if k not in self.p]
        if missing:
            raise ModelError("checkpoint is missing weights: " + ", ".join(sorted(missing)[:8]))
        self.params = int(self.meta.get("params") or sum(v.size for v in self.p.values()))
        self.step = int(self.meta.get("step") or 0)
        self.last_loss = self.meta.get("last_loss")
        self.kind = self.meta.get("kind") or ""

    def required_keys(self):
        keys = ["wte", "wpe", "lng", "lnb"]
        for i in range(self.L):
            keys += ["l" + str(i) + "." + s for s in ("ln1g", "ln1b", "wqkv", "bqkv", "wo", "bo", "ln2g", "ln2b", "w1", "b1", "w2", "b2")]
        return keys

    def info(self):
        return {
            "file": self.path.split("/")[-1],
            "params": self.params,
            "context": self.T,
            "vocab": self.V,
            "layers": self.L,
            "heads": self.H,
            "width": self.d,
            "step": self.step,
            "last_loss": self.last_loss,
            "corpus": self.kind,
        }

    def encode(self, text):
        return [self.stoi[c] for c in (text or "") if c in self.stoi]

    def step_forward(self, ids, cache=None):
        p = self.p
        ids = np.asarray(ids, dtype=np.int64).reshape(1, -1)
        batch, steps = ids.shape
        start = 0 if cache is None else int(cache[0]["t"])
        total = start + steps
        if total > self.T:
            raise ModelError("sequence is longer than the checkpoint window of " + str(self.T))
        d, H, hd = self.d, self.H, self.hd
        x = p["wte"][ids] + p["wpe"][start:total][None, :, :]
        mask = np.where(np.arange(total)[None, :] <= np.arange(start, total)[:, None], 0.0, -1e9).astype(np.float32)[None, None]
        fresh = []
        for i in range(self.L):
            k = "l" + str(i) + "."
            mu = x.mean(-1, keepdims=True)
            xc = x - mu
            rstd = 1.0 / np.sqrt((xc * xc).mean(-1, keepdims=True) + 1e-5)
            ln1 = (xc * rstd) * p[k + "ln1g"] + p[k + "ln1b"]
            qkv = (ln1 @ p[k + "wqkv"] + p[k + "bqkv"]).reshape(batch, steps, 3, H, hd).transpose(2, 0, 3, 1, 4)
            q, kk, vv = qkv[0], qkv[1], qkv[2]
            if cache is not None:
                kk = np.concatenate([cache[i]["k"], kk], axis=2)
                vv = np.concatenate([cache[i]["v"], vv], axis=2)
            fresh.append({"k": kk, "v": vv, "t": total})
            sc = (q @ kk.transpose(0, 1, 3, 2)) * (1.0 / np.sqrt(hd)) + mask
            sc = sc - sc.max(-1, keepdims=True)
            e = np.exp(sc)
            att = e / e.sum(-1, keepdims=True)
            y = (att @ vv).transpose(0, 2, 1, 3).reshape(batch, steps, d)
            x = x + (y @ p[k + "wo"] + p[k + "bo"])
            mu2 = x.mean(-1, keepdims=True)
            xc2 = x - mu2
            rstd2 = 1.0 / np.sqrt((xc2 * xc2).mean(-1, keepdims=True) + 1e-5)
            ln2 = (xc2 * rstd2) * p[k + "ln2g"] + p[k + "ln2b"]
            h1 = ln2 @ p[k + "w1"] + p[k + "b1"]
            a1 = 0.5 * h1 * (1.0 + np.tanh(np.sqrt(2.0 / np.pi) * (h1 + 0.044715 * h1 * h1 * h1)))
            x = x + (a1 @ p[k + "w2"] + p[k + "b2"])
        mu = x.mean(-1, keepdims=True)
        xc = x - mu
        rstd = 1.0 / np.sqrt((xc * xc).mean(-1, keepdims=True) + 1e-5)
        xf = (xc * rstd) * p["lng"] + p["lnb"]
        return xf @ p["wte"].T, fresh

    def pick(self, logits, rng, temperature, top_p):
        logits = np.asarray(logits, dtype=np.float64) / max(float(temperature), 1e-3)
        order = np.argsort(logits)[::-1]
        keep = max(1, int(round(top_p * len(order)))) if top_p < 1 else len(order)
        cut = logits[order[keep - 1]]
        logits = np.where(logits < cut, -1e30, logits)
        logits = logits - logits.max()
        probs = np.exp(logits)
        probs /= probs.sum()
        return int(rng.choice(len(probs), p=probs))

    def generate(self, prompt, max_tokens=80, temperature=0.7, top_p=0.95, seed=None, should_stop=None):
        limit = self.T
        reprime = max(16, limit // 2)
        seed_ids = self.encode(prompt)[-limit:] or [0]
        rng = np.random.default_rng(abs(seed if seed is not None else hash(prompt)) % (2 ** 31))
        logits, cache = self.step_forward(np.array([seed_ids], dtype=np.int64))
        out = []
        for _ in range(int(max_tokens)):
            if should_stop is not None and should_stop():
                break
            token = self.pick(logits[0, -1], rng, temperature, top_p)
            ch = self.chars[token]
            out.append(ch)
            text = "".join(out)
            if text.endswith("\n### ") or "\n### " in text or "\n--- sample" in text:
                break
            if int(cache[0]["t"]) + 1 > limit:
                seq = self.encode(prompt + text)[-reprime:] or [0]
                logits, cache = self.step_forward(np.array([seq], dtype=np.int64))
            else:
                logits, cache = self.step_forward(np.array([[token]], dtype=np.int64), cache)
            yield ch
        return
