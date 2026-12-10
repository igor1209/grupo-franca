"""Regra canônica de temperatura do lead (única fonte, usada pela plataforma, Luiza e agentes).

Fatos são campos de gf_lead_info sobre o lead. next_action é ação futura: não é fato e não conta.
frio até 2 fatos · morno de 3 a 5 · quente a partir de 6.
A aderência ao ICP é outra avaliação (agente Comercial) e não entra aqui.
"""

NOT_FACTS = ('next_action',)
FACTS_SQL = 'field NOT IN (%s)' % ','.join("'%s'" % f for f in NOT_FACTS)


def temperature(known):
    """known = número de fatos (sem next_action)."""
    return 'frio' if known <= 2 else 'morno' if known <= 5 else 'quente'
