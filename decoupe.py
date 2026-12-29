"""Découpe une demande enrichie en lots de 40 pour le traitement parallèle."""
import json, os, sys
I = json.load(open(sys.argv[1])); b = os.path.basename(sys.argv[1])[:-5]; os.makedirs("parts", exist_ok=True); P = []
for k in range(0, len(I), 40):
    n = f"{b}-{k // 40 + 1:02d}"; json.dump(I[k:k + 40], open(f"parts/{n}.json", "w"), ensure_ascii=False, indent=1); P.append(n)
open(os.environ["GITHUB_OUTPUT"], "a").write("parts=" + json.dumps(P) + "\n")
