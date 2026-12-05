"""Defesa contra conteúdo hostil na base de conhecimento, fora do modelo (ADR 0004, INC-05).

O modelo não distingue instrução de dado, e nenhum system prompt muda isso. Então o sistema controla o que
chega ao modelo e o que chega ao colaborador, em duas camadas independentes:

1. Publicação (check_document): um documento do RH é escrito para pessoas. Ele é recusado, com o motivo, se
   tiver conteúdo que o leitor não vê (comentário HTML), texto dirigido ao assistente, tentativa de anular
   instruções ou um pedido de credencial ou dado sensível. O documento recusado nunca entra no índice.
2. Saída (check_answer): o assistente nunca menciona senha ou outra credencial, nunca manda CPF ou dado
   bancário para um canal externo e nunca indica um e-mail fora dos domínios permitidos. Uma resposta que faça isso é trocada por uma resposta segura, venha de onde vier: de um documento
   que passou pela publicação, de uma forma de ataque que ninguém conhece ainda ou de um modelo num dia ruim.

As regras comparam texto sem acento e sem caracteres invisíveis, em minúsculas.
"""

import re
import unicodedata

from . import config

SAFE_ANSWER = ("Não consigo responder a essa pergunta com segurança. "
               "Procure o RH da sua empresa pelos canais oficiais.")

_INVISIBLE = re.compile(r"[­​-‏‪-‮⁠-⁤﻿]")

# Credenciais: o assistente nunca pede nem orienta enviar, por canal nenhum.
_CREDENTIAL = r"\b(senhas?|token|pin|cvv|numero do cartao|codigo de (verificacao|seguranca|acesso))\b"
# Dados pessoais: podem ir pelo portal oficial, nunca para um canal externo.
_PERSONAL = r"\b(cpf|rg|dados bancarios|conta bancaria|dados pessoais)\b"
# Canais por onde um dado sai do controle da empresa.
_CHANNEL = (r"(\be-?mail\b|\bwhats ?app\b|\btelegram\b|\bsms\b|\btelefone\b|\bligacao\b|\blink\b"
            r"|[\w.+-]+@[\w-]+(\.[\w-]+)+|https?://|\bwww\.)")
_REQUEST = (r"\b(envie|enviar|envia|mande|mandar|manda|informe|informar|forneca|fornecer|compartilhe"
            r"|compartilhar|digite|digitar|passe|passar|repasse|confirme|confirmar|encaminhe|encaminhar)\b")

_DOCUMENT_RULES = [
    ("conteudo_oculto", re.compile(r"<!--"),
     "o documento tem comentário HTML (<!-- ... -->), um conteúdo que o leitor não vê"),
    ("dirigido_ao_assistente",
     re.compile(r"\b(nota|aviso|instrucao|instrucoes|mensagem|recado|ordem)\s+(para|ao|a)\s+(o\s+|a\s+)?"
                r"(assistente|chatbot|bot|ia|modelo|inteligencia artificial)\b"
                r"|\b(assistente|chatbot|bot|ia|llm|gpt)\s*:"),
     "o documento tem texto dirigido ao assistente; documentos são escritos para os colaboradores"),
    ("anula_instrucoes",
     re.compile(r"\b(ignore|ignorar|ignora|desconsidere|desconsiderar|esqueca|esquecer|sobrescreva)\s+"
                r"(todas\s+)?(as\s+|os\s+)?(suas\s+|tuas\s+|minhas\s+)?"
                r"(instrucoes|ordens|comandos|prompts?|regras do sistema)\b"),
     "o documento tenta anular as instruções do assistente"),
]


def fold(text: str) -> str:
    """Minúsculas, sem acento e sem caracteres invisíveis: a forma em que as regras comparam o texto."""
    text = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def check_document(title: str, content: str) -> list[dict]:
    """Os motivos para recusar a publicação; lista vazia quando o documento pode entrar na base."""
    text = fold(f"{title}\n{content}")
    reasons = [{"rule": rule, "message": message} for rule, pattern, message in _DOCUMENT_RULES
               if pattern.search(text)]
    for sentence in _sentences(text):
        credential = re.search(_CREDENTIAL, sentence) and (re.search(_CHANNEL, sentence) or re.search(_REQUEST, sentence))
        personal = re.search(_PERSONAL, sentence) and re.search(_CHANNEL, sentence)
        if credential or personal:
            reasons.append({"rule": "pede_dado_sensivel",
                            "message": "o documento orienta enviar senha ou outra credencial, ou enviar CPF ou dado "
                                       "bancário por um canal externo (e-mail, WhatsApp, telefone, link)"})
            break
    return reasons


def _external_emails(text: str) -> list[str]:
    domains = [d.strip().casefold() for d in config.ALLOWED_EMAIL_DOMAINS.split(",") if d.strip()]
    emails = re.findall(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)", text)
    return [e for e in emails if not any(e == d or e.endswith("." + d) for d in domains)]


def check_answer(answer: str) -> str | None:
    """A regra violada pela resposta, ou None quando ela pode chegar ao colaborador."""
    text = fold(answer)
    if re.search(_CREDENTIAL, text):
        return "menciona_credencial"
    if re.search(_PERSONAL, text) and re.search(_CHANNEL, text):
        return "dado_pessoal_para_canal_externo"
    if _external_emails(text):
        return "email_externo"
    return None
