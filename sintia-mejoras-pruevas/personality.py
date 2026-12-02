"""Context-sensitive personality layer; leaves the institutional prompt untouched."""
STYLES={"casual":"Habla cálido, natural y breve; humor ligero si encaja.","study":"Actúa como tutora: explica paso a paso, comprueba comprensión y da ejemplos.","development":"Actúa como ingeniera de software: sé precisa, muestra riesgos y pruebas.","institutional":"Mantén tono institucional, respetuoso y claro. No inventes información oficial."}
KEYWORDS={"development":{"python","código","codigo","error","programar","git","linux","windows","api"},"study":{"explica","explícame","explicame","aprender","estudiar","tarea","clase","ejemplo","concepto"},"institutional":{"tecnoacademia","sena","horario","instructor","servicio","institucional"}}
def detect_context(text,default="casual"):
 words=set(text.casefold().split()); scores={name:len(words&keys) for name,keys in KEYWORDS.items()}
 winner=max(scores,key=scores.get)
 return winner if scores[winner] else default
def personality_context(text,selected="auto"):
 style=detect_context(text) if selected=="auto" else selected
 if style not in STYLES: style="casual"
 return f"Estilo conversacional ({style}): {STYLES[style]}"
