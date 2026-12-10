# Análise do Twenty (referência de interface)

Medido em 05/12/2026 numa instância local do Twenty (`localhost:3000`, tema escuro, viewport 1440 × 900), lendo os estilos calculados da própria página. Valores em px, a menos que indicado. Cores em hex (o Twenty usa `display-p3`; aqui convertidas por arredondamento, então podem diferir 1–2 pontos).

Objetivo deste documento: servir de base para um redesenho **minimalista, com mais cor e vida** no Grupo França, sem copiar o Twenty literalmente.

## 1. Princípios que sustentam o visual

1. **Uma escala só.** Tudo vem de tokens (`--t-*`, 1.031 variáveis): cor, espaço, raio, fonte, ícone, sombra. Nenhum valor solto.
2. **Cinza neutro em camadas, cor só onde carrega significado.** O chrome é quase todo cinza. A cor aparece em três lugares: ação primária (azul), estado/etapa (tags) e ícone/avatar de entidade.
3. **Densidade alta, respiro curto.** Corpo em 13 px, linhas de 32 px, espaços de 4/8/12/16. Nada de cartões grandes nem sombras fortes.
4. **Bordas finas em vez de sombras.** Separação por borda de 1 px e por mudança sutil de fundo (de 3% a 6% de branco).
5. **Interação silenciosa.** Hover é um fundo `rgba(255,255,255,.03–.06)` com transição de 100 ms; sem animação decorativa.

## 2. Tokens

### Fundos (tema escuro, do mais fundo ao mais claro)
| Token | Valor | Uso |
|---|---|---|
| background-primary | `#171717` | página, linhas de tabela, colunas do kanban |
| background-secondary | `#1b1b1b` | cartões do kanban, superfícies elevadas |
| background-tertiary | `#1d1d1d` | variação de superfície |
| background-quaternary | `#222222` | controles, chips |
| transparent-lighter / light / medium / strong | `#ffffff08` / `0f` / `1a` / `24` | hover, selecionado, chips, ativo |
| overlay-primary / secondary | `#000000b8` / `#0000005c` | fundo de modal |
| danger / danger-solid | `#361519` / `#be3c39` | erro |

### Texto
| Token | Valor | Uso |
|---|---|---|
| font-color-primary | `#ebebeb` | texto principal |
| secondary | `#b3b3b3` | texto de apoio, nomes de visão |
| tertiary | `#818181` | rótulos de coluna e de campo |
| light | `#666666` | desativado, dicas |
| extra-light | `#4c4c4c` | decorativo |
| inverted | `#171717` | texto sobre botão claro |

### Bordas
`color-light #1d1d1d` · `medium #222` · `strong #484848` · `transparent-strong #ffffff12` · `blue #3e4f93` · `danger #591c24`.
Raios: `xs/sm-round 4` · `sm/md-round 8` · `md 16` · `lg-round 12` · `lg 32` · `pill 999`.

### Espaços
Múltiplos de 4: `0.5→2 · 1→4 · 1.5→6 · 2→8 · 3→12 · 4→16 · 5→20 · 6→24 · 7→28 · 8→32 · 9→36 · 10→40 · 12→48`. Os usados na interface ficam entre 2 e 16.

### Tipografia
Família **Inter**. Base 13 px (`font-size-md` = 1rem sobre raiz de 13 px). Escala: `xxs 8,1` · `xs 11,05` · `sm 12` · `md 13` · `lg 16` · `xl 20` · `xxl 24`. Pesos: 400, 500, 600. Entrelinha: `md 1.1`, `lg 1.5`.

### Ícones
**Tabler**, 16 px (`sm 14`, `lg 20`, `xl 24`). Traço **1,6** (`stroke-sm`), 2 em navegação, 2,5 em ênfase.

### Sombras
`light: 0 2px 4px #0000000a, 0 0 4px …` · `strong: 2px 4px 16px #00000029, 0 2px 4px …` · `underline: 0 1px 0 #00000052`. Usadas só em menus flutuantes.

### Cor de acento (azul)
Escala de 12 passos: `1 #11131e · 2 #151725 · 3 #1b2446 · 4 #212e5e · 5 #2a3870 · 6 #344380 · 7 #3e4f93 · 8 #495cac · 9 #4662d5 · 10 #5a71dd · 11 #a1b0ff · 12 #d8e1fc`. O botão primário usa o passo 9.

### Tags (fundo / texto), por cor
O Twenty tem 27 famílias de cor com par fundo/texto, sempre com **fundo muito escuro e texto claro da mesma matiz**. As que aparecem no CRM:
| Cor | Fundo | Texto |
|---|---|---|
| red | `#361519` | `#ff918c` |
| purple | `#2d1d39` | `#cc9eff` |
| blue | `#1b2446` | `#a1b0ff` |
| green | `#1a2c22` | `#6fd392` |
| yellow | `#2b230a` | `#f2e264` |
| orange | `#301f0e` | `#ffa161` |
| sky | `#17273e` | `#89c5ec` |
| turquoise | `#162d2a` | `#63d5b7` |
| pink | `#32192e` | `#ff88c7` |
| gray | `#191919` | `#b3b3b3` |

Regra: o fundo é o passo 2–3 da escala da matiz, o texto o passo 11. Isso dá contraste de leitura sem berrar.

## 3. Estrutura da tela

```
┌ barra lateral 220 ┬ cabeçalho da página 48 ───────────────────────┬ painel 400 ┐
│ workspace   48    │ ícone + título        [Criar]  ⋮              │ registro   │
│ abas Início/IA/⚙  ├ barra de visão 32: "All X · 5"  Filtro Classificar Opções │
│ Workspace         │ tabela / kanban                               │            │
│  Empresas   28    │                                               │            │
│  Pessoas …        │                                               │            │
└───────────────────┴───────────────────────────────────────────────┴────────────┘
```

### Barra lateral
- Largura **220** (recolhida: **48**, só ícones). Sem borda grossa; separador de 1 px.
- Topo de 48 px: seletor de workspace (avatar 14 px redondo + nome + seta), busca, botão de recolher.
- Abaixo, 3 abas-ícone (Início, IA, Configurações) com chip de 3% de branco na ativa.
- Seção com rótulo **"Workspace"** em 11 px / 600 / `#818181`, sem caixa alta.
- Item de navegação: **208 × 28**, padding 4, gap 2 entre itens, ícone 16 px + texto 13 px/400 (500 quando ativo), raio 16, fundo ativo `#ffffff0f`. Cada objeto tem ícone próprio (prédio, pessoa, alvo, caixa de seleção, nota, painel).
- Rodapé: itens de menor peso (Automações, Campanhas) com seta de subitem.

### Cabeçalho e barra de visão
- Cabeçalho **48 px**: ícone da entidade + título em 13 px/500 à esquerda; à direita o botão **Criar** (66 × 24, azul passo 9, borda branca 6%, texto 13/500, raio 16), um botão de IA e um menu ⋮.
- Barra de visão logo abaixo (**32 px**): seletor da visão (chip "All Companies · 5", 24 px, raio 16) e, à direita, **Filtro · Classificar · Opções** como botões de texto 24 px sem borda.

### Tabela
- Cabeçalho de coluna **32 px**, linhas de dados **33 px** (32 + 1 de borda), padding horizontal da célula **8**, coluna de checkbox **32**.
- Cabeçalho: ícone 16 do tipo de campo + nome em 13/500, cor `#818181`. Dados: 13/400, `#ebebeb`.
- Nome da linha vira **chip** (logotipo/avatar 14 px + nome) com fundo `#ffffff08`.
- Valores de relação e link também são chips: **20 px de altura, padding 4/8, raio 999, borda 1 px `#484848`**.
- Última linha "+ Adicionar novo" e rodapé de agregados (Calcular, Contar todos, Vazio %). O rodapé é uma linha, não um cartão.
- Sem listras e sem fundo alternado. Separação só por borda inferior.

### Kanban
- Colunas de **200 px**, fundo `#171717`, padding 0 8 8; o fundo do quadro é mais escuro que a coluna.
- Cabeçalho da coluna: **tag colorida com o nome da etapa** (20 px, padding 0 8, raio 4) + **soma** ao lado em cinza ("80k").
- Cartão: **184 px**, fundo `#1b1b1b`, borda 1 px `#222`, raio 8, sem sombra. Título 13/500; abaixo, linhas "ícone + valor" (valor, responsável, data, empresa) com chips.
- Cartão selecionado: fundo de acento 2 (`#151725`) e borda `#3e4f93`.
- "+ Novo" no pé de cada coluna.

### Painel de detalhe (lateral, 400)
- Abre sem sair da lista. Cabeçalho 48 px (avatar + título 13/600 + expandir/fechar).
- Abas de 40 px (Início, Linha do tempo, Tarefas, +2 Mais), aba ativa com sublinhado.
- Conteúdo com padding 4/16/16. **Seções recolhíveis** ("Negócio", "Relações", "Sistema") com título 13/500.
- Cada campo: linha de **24 px**, rótulo à esquerda em **12 px / `#818181` / coluna de 110**, valor à direita 13 px. Valor de estado como tag colorida. Edição inline ao clicar.
- Relações viram chips clicáveis (avatar 14 + nome).

### Menus flutuantes (dropdown)
- Largura **320**, fundo `#00000080` com **desfoque** de fundo, borda 1 px `#222`, **raio 16**, sombra `2px 4px 16px #00000029`.
- Itens de **32 px**, ícone 16 + texto 13. Rótulo de seção 11 px/600 `#818181`. Campo de busca no topo. Padding interno 4.

## 4. Padrões de interação
- Tudo clicável tem estado de hover (`#ffffff0f`) com transição `background .1s ease`.
- Editar é **inline**: clicar no valor vira campo. Não há botão "Editar" nem formulário separado para a maioria dos campos.
- Criar abre o painel lateral com o registro vazio, não uma janela por cima.
- Esqueleto de carregamento no lugar de spinner; estado vazio com ação ("+ Adicionar novo").
- Comando global (menu de comando / busca) e atalhos de teclado.

## 5. Onde o Grupo França diverge hoje

| Aspecto | Twenty | Grupo França (hoje) |
|---|---|---|
| Camadas de CSS | 1 sistema de tokens | 6 arquivos empilhados (`styles → visual → workplace → calendar → platform → layout`), 3 temas escuros que se sobrescrevem |
| Fundo escuro | `#171717`, camadas de 3–6% de branco | `#000` + vidro com `blur(26px)` e várias cores de superfície |
| Corpo de texto | 13 px | 9–12 px misturados; títulos de página 28 px |
| Barra lateral | 220, itens 28, sem caixa | 235, padding 32/16, grupos expansíveis longos |
| Cabeçalho | 48 | 70 |
| Linha de tabela | 33, célula 8 | ~64–80 (avatar + 2 linhas), célula 23 → 10 |
| Raios | 4 / 8 / 16 / pill, por papel | 8–11 e 50% misturados |
| Cor | acento + tags por estado + ícones | quase só azul, estados em cinza |
| Cartões | borda 1 px, sem sombra, 8 de raio | glass + sombras, cartões grandes de indicador |
| Edição | inline + painel lateral | modal e botão "Editar cadastro" |
| Ícones | Tabler 16, traço 1,6 | Tabler 16 (já migrado) |

## 6. Direção proposta (não implementada)

**Minimalista + cor com função**, sem copiar:

1. **Um arquivo de tokens** (`tokens.css`) com a escala acima como base e a **identidade França** por cima: um acento próprio (hoje azul `#367bf5`) e um segundo tom quente para dar vida (etapas, destaques, avatares).
2. **Cor por significado:** etapa do funil, temperatura (frio azul, morno amarelo, quente laranja/vermelho), resultado (ganho verde, perdido vermelho) como **tags** de fundo escuro + texto claro, como as do Twenty.
3. **Superfícies planas:** trocar vidro e sombras por 3 camadas de cinza + borda de 1 px. Remover `#000` puro.
4. **Densidade:** base de 13 px, linha de tabela 33 px com avatar de 14 px na mesma linha, cabeçalho 48, barra lateral 220.
5. **Estrutura:** painel lateral de detalhe no lugar do modal de ficha; edição inline; barra de visão (filtro, ordenação) como em lista.
6. **Ordem de trabalho sugerida:** tokens → barra lateral e cabeçalho → tabela (Contatos) → kanban (Funil) → painel de detalhe → demais telas. Cada etapa com commit próprio e verificação visual.

Risco principal: o CSS atual está em 6 arquivos com regras que se anulam. Antes de mexer no visual vale **consolidar em um sistema só**, senão cada ajuste novo vira mais uma camada.

## 6b. Seção por seção do workspace do Twenty (visitadas em 05/12/2026)

A barra lateral muda de conteúdo conforme a aba do topo: **Início** (objetos), **IA** (histórico de conversas) e **Configurações** (menu de ajustes). O mesmo esqueleto (cabeçalho de 48 px, conteúdo abaixo) vale para todas.

| Seção | Como é | O que levar para o Grupo França |
|---|---|---|
| **Empresas / Pessoas** | Tabela com visão nomeada ("All Companies · 5"), colunas com ícone do tipo de campo, nome da linha como chip com avatar, relações como chips de borda fina, rodapé "Calcular" com agregados (contar, % vazio). | Já aplicado em Contatos. Falta: agregados no rodapé e escolher colunas visíveis (menu "Filtro" lista Campos visíveis/ocultos). |
| **Oportunidades** | Kanban "Por Fase": tag colorida por etapa + soma do valor, cartão com linhas "ícone + valor" (valor, responsável, data, empresa), "+ Novo" no pé da coluna, cartão selecionado com borda azul. | Funil já tem a tag. Falta: soma por coluna (nº de contatos já aparece), "+ Novo" por coluna e cartão selecionado. |
| **Tarefas** | Mesmo kanban, por status: To do (azul-céu), In progress (roxo), Done (verde); colunas vazias só com "+ Novo". | Retornos pendentes e tarefas do funil podem seguir este desenho (hoje são lista). |
| **Notas** | Tabela (Título, Relações, Corpo, Criado por, Data); estado vazio com **ilustração isométrica azul**, título "Adicione seu primeiro Nota", frase de apoio e botão "+ Adicionar". | Estados vazios com ilustração colorida e uma ação, no lugar do ícone cinza genérico. |
| **Painéis** | Lista de painéis; cada painel é uma **grade de 2 colunas de widgets**: cartão `#1b1b1b`, borda 1 px `#1d1d1d`, **raio 16**, padding 8, título 13/500. Gráficos: rosca com total no centro (escala de laranja), barras por etapa do funil (verde), linha de receita; widget de texto (markdown). Cabeçalho com "Editar". | Visão geral vira grade de widgets de mesma altura com gráfico de verdade (rosca de temperatura, barras do funil, linha de conversas) em vez de só números. |
| **Automações** | Pasta com 3 filhos (Workflows, Execuções do Workflow, Agentes) em árvore com linha de conexão. Lista de workflows com status em tag ("Ativo" verde). O editor mostra o fluxo como **nós verticais** (cartão com ícone em quadrado colorido, rótulo pequeno "Acionar"/"Dados" e título), linhas ligando, "+" no fim; abas "Visão geral / Fluxo / Execuções" no centro do cabeçalho. | **Cadências** ficam parecidas: lista com status em tag e editor de passos em nós verticais com "+" no fim, abas Visão geral/Fluxo/Execuções. |
| **Campanhas** | Pasta com Campanhas e Listas; estado vazio com a mesma ilustração. | Histórico de cadências e Fila de discagem como filhos de uma pasta. |
| **IA** | Página de conversa: avatar redondo azul centrado, nome "Ada — Seu assistente de IA", 3 chips de sugestão ("Criar um fluxo de trabalho", "Criar um registro", "Veja o que posso fazer"), caixa de mensagem fixa embaixo (anexo, microfone, enviar). Aviso vermelho quando não há provedor configurado. | A tela de assistente (Luiza/Assistente) pode ganhar esse formato; hoje é formulário. |
| **Configurações** | Barra lateral troca para o menu de ajustes agrupado em **Usuário** (Perfil, Experiência, Preferências), **Workspace** (Geral, Modelo de Dados, Disposição, Membros, Desenvolvedores, Aplicativos, IA, Comunicação) e **Outros** (Admin, Comunidade, Documentação, Sair). Conteúdo numa coluna central estreita (~400–620 px); cada bloco tem título 13/500, descrição cinza e campo; zona de perigo no fim. Cabeçalho com trilha ("Usuário / Perfil"). | Hoje Configuração é um submenu com 3 itens e páginas largas. Ir para menu próprio agrupado e conteúdo em coluna estreita; mover Equipe e Aprovações para dentro. |
| **Modelo de Dados** | Diagrama dos objetos no topo, tabela (Nome, Aplicativo, Campos, Registros) e botão "Adicionar Objeto" no cabeçalho. | Referência para a tela de campos personalizados, se um dia houver. |
| **404** | Ilustração pixel-art magenta sobre o app desfocado, "Fora do caminho comum" e botão "Voltar ao conteúdo". | Página de erro com personalidade (cor e frase), no lugar de texto cru. |

### O que isso diz sobre "cor e vida"
- A cor vive em **três lugares**: tags de estado, ícones coloridos por objeto na barra lateral e **ilustrações dos estados vazios e do 404**. O restante é cinza.
- Cada objeto tem **sua cor de ícone** na navegação (empresas azul, pessoas azul, oportunidades vermelho, tarefas turquesa, notas verde, painéis cinza, automações laranja, campanhas roxo).
- Gráficos usam **uma escala de uma matiz** por gráfico (laranja na rosca, verde nas barras), nunca arco-íris.
- **Raio:** cartões e widgets 16, tags 4, itens e botões pequenos 8 (a medição anterior de 16 nos botões ficou em dúvida).

## 7. O que não medi

- Menu de comando (Ctrl+K) não abriu na minha sessão; o desenho dele não está medido.
- Tema claro do Twenty não foi inspecionado (só o escuro).
- A aba Início (página inicial), Membros, Geral e o registro completo de uma empresa não foram capturados (o painel do navegador caiu no meio).
- Animações (duração e curva) além da transição de hover de 100 ms.
- Responsividade do Twenty em telas pequenas.
