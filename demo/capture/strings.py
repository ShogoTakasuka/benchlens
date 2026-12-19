"""SPEC §4 input allowlist. UI selector labels belong in scripts, not here.

P1/P1J text below is only the source for placeholder drawings and notes JSON.
Passwords/API keys are the explicitly authorized generated secrets, entered
only through CaptureContext.secret() into existing password inputs.
"""
STRINGS = {
    "en": {
        "username": "demo", "profile": "Demo server", "preset": "Demo eLabFTW",
        "experiments": tuple(f"Demo experiment {i}" for i in range(1, 5)),
        "api_key_name": "BenchLens",
        "second_user": "Demo User B",
        "tags": ("demo", "sample"), "categories": ("Synthesis", "Measurement"),
        "admin_username": "demo-admin", "new_username": "demo2", "reference_labels": ("Homo-X", "Homo-Y"),
        "additional_instructions": "", "headings": ("Procedure", "Results"),
        "table_labels": ("Volume", "Time", "Count"),
        "memo": "Check",
    },
    "ja": {
        "username": "demo", "profile": "デモサーバー", "preset": "Demo eLabFTW",
        "experiments": tuple(f"デモ実験 {i}" for i in range(1, 5)),
        "api_key_name": "BenchLens",
        "second_user": "Demo User B",
        "tags": ("demo", "sample"), "categories": ("合成", "測定"),
        "admin_username": "demo-admin", "new_username": "demo2", "reference_labels": ("Homo-X", "Homo-Y"),
        "additional_instructions": "", "headings": ("手順", "結果"),
        "table_labels": ("体積", "時間", "個数"),
        "memo": "確認",
    },
}

# Source text only: placeholder drawings and make_notes.py. Runtime reads notes.json.
NOTE_P1 = (
    "2026-12-01   Precipitation of X/Y polymers",
    "Samples: Homo-X, Homo-Y, XY-50 (copolymer, X:Y = 50:50)",
    "Each 0.5 g in THF 5 mL",
    "Drop into methanol 50 mL, stirring",
    "Filter, dry in vacuum at 40 °C, 12 h",
    "2026-12-02",
    "Result",
    "Homo-X: white fine powder, small flakes, 0.46 g",
    "Homo-Y: white powder, large flat chunks, 0.44 g",
    "XY-50: few small flakes, 0.41 g",
    "Next: NMR for composition.",
)

NOTE_P1J = (
    "2026/12/01   X/Y ポリマーの析出",
    "試料: Homo-X、Homo-Y、XY-50(コポリマー、X:Y = 50:50)",
    "各 0.5 g を THF 5 mL に溶解",
    "メタノール 50 mL に撹拌しながら滴下",
    "ろ過し、40 °C で 12 時間真空乾燥",
    "2026/12/02",
    "結果",
    "Homo-X: 白色の細かい粉末、小さな薄片、0.46 g",
    "Homo-Y: 白色の粉末、大きな平たい塊、0.44 g",
    "XY-50: 小さな薄片が少量、0.41 g",
    "次: NMR で組成を確認",
)
