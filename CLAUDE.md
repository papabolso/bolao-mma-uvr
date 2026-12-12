# Bolão MMA UVR

App de bolão de MMA para um grupo de ~10 amigos. Zerado a cada evento (UFC / DWCS).
Admin = o dono do repo (Luis Fillipe). Interface e comentários **em português**.

## Stack

- **Streamlit** (`app.py`, arquivo único, ~190 KB) hospedado no Streamlit Community Cloud
- **Supabase** (Postgres) como banco — projeto `seexgvfglqecvuvpgeus`
- Credenciais em `.streamlit/secrets.toml` (nunca no repo)
- `requirements.txt` exige **streamlit>=1.65** (`st-key-` desde 1.39; `key`/`on_change` no `st.popover` e
  `st.container(horizontal=True)` são da 1.65)

## Banco

| Tabela | Colunas |
| --- | --- |
| `lutas` | id, lutador_1, lutador_2, tipo, ordem, foto_1, foto_2, band_1, band_2, rec_1, rec_2, hist_1, hist_2, nasc_1, nasc_2 |
| `palpites` | id, nome, luta_id, palpite, fotn_1, fotn_2, potn_1, potn_2, created_at |
| `resultados` | luta_id, vencedor_real, pontos |
| `config` | id, fotn_1, fotn_2, potn_1, potn_2, f2_especial, bloqueado, abertura, fechamento, tema |

`tipo`: `F1` (luta principal, 2 pts), `F2` (co-main, 2 pts se `f2_especial`), `PRELIM` (1 pt).
`ordem` 1 = luta principal. As preliminares acontecem **antes** na vida real, mas vêm por último na lista.

**RLS está DESLIGADO nas 4 tabelas, sem políticas.** Isso só é seguro porque o Streamlit roda no
servidor e a chave fica no `secrets.toml`, fora do navegador. Se um dia o frontend virar site no
browser, **ligar RLS é pré-requisito**, não ajuste final.

## Desempate do ranking

`Pontos` → `Acertos` → `Luta_1` → `Luta_2` → … → `Nome` (alfabético **crescente**).
Consequência não óbvia: **cartões idênticos nunca empatam** — ganha quem vem antes no alfabeto.
Já aconteceu de participante ficar com 0% de chance matemática por ser clone de outro.

## Armadilhas do Streamlit (custaram horas — leia antes de mexer na UI)

1. **`st.markdown` remove `<img>` e `onerror`.** Imagem só entra por `components.html` (iframe,
   não sanitiza) ou como `background-image` dentro de `<style>` — essa passa.
2. **`components.html` é iframe: não devolve valor pro Python.** Serve para exibir, nunca para
   capturar clique.
3. **Especificidade.** O CSS global do app e o `extra_css` de cada tema têm regras
   `div[data-testid="stButton"]>button{...!important}` (0,1,2). Regra por card precisa ser
   `.st-key-<key> div[data-testid="stButton"]>button` (0,2,2) para vencer.
4. **A regra base tem `padding:.8rem 1rem!important`.** Qualquer padding próprio precisa de
   `!important`, senão o label volta ao centro vertical e cai em cima da foto.
5. **O tema impõe `clip-path` diagonal e `font-family:'Anton'`.** Anular com
   `clip-path:none!important; font-family:inherit!important` onde não se quer.
6. **Streamlit põe `white-space:nowrap` no `<p>` do botão.** Para o nome quebrar linha, a regra
   tem que mirar o `<p>`, não o `<button>`.
7. **Nunca empilhar dois `position:absolute`** (container + `<p>`). O `<p>` passa a se posicionar
   pelo container e sai do botão. Posicionar só o `stMarkdownContainer`; `<p>` fica `static`.
8. **Chaves de CSS.** O bloco de tema é f-string → `{{` e `}}`. O bloco estático (depois de
   `+ _ROOT_VARS + """`) usa chave simples. Confundir isso quebra o parse.
9. **Abas no 1.65 não são mais `button[role=tab]`.** Agora é `div[data-testid="stTab"][aria-selected="true"]`
   e o sublinhado é `.react-aria-SelectionIndicator`. Regras antigas de aba nos temas não pegam.

## Escolha clicável (tela de palpites)

Cada lutador é um `st.button` real, estilizado via a classe `st-key-<key>` que o Streamlit gera
a partir do `key=` (recurso oficial desde **1.39**). A foto entra como `background-image` no
`::before`, a bandeira como camada de fundo do próprio botão, e o check no `::after`.

- Estado em `st.session_state[f"pick_{lid}"]`, começa **vazio** (o `st.radio` antigo vinha com o
  lutador 1 pré-marcado e deixava enviar no automático).
- O envio valida e bloqueia se faltar luta.
- Todo o CSS sai num `<style>` único **depois** dos botões — assim o estado selecionado aparece
  no mesmo ciclo, sem reload extra.

Se o `requirements.txt` cair abaixo de 1.39, os botões continuam funcionando mas ficam sem estilo.

**Fluidez no celular** (cada toque era um rerun do app inteiro, ~1 s no Streamlit Cloud):

- **Seleção instantânea:** `PICK_JS` (injetado por `components.html`, iframe da mesma origem, que
  alcança `window.parent.document`) marca no clique o card tocado com `data-pk="on"` e o adversário
  com `"off"`. Cada card já traz no CSS o estado **oposto** sob `.st-key-X[data-pk=...]`
  (`_cores_pick(..., oposto=True)`), então pinta antes do servidor responder. Quando o rerun chega,
  o estado real bate com o que já está na tela. Usa `click` e não `pointerdown`: começar a rolar a
  tela em cima de um card não pode marcar palpite.
- **`@st.fragment` em `_tela_palpites`:** o toque refaz só a tela de palpites (não o hero, o
  ranking e o admin). Por isso o envio **reconfere o status** (`status_bolao`, com
  `load_config.clear()`) antes de gravar, e depois de salvar faz `st.rerun()` do app inteiro para o
  ranking ver o envio. A mensagem, o gong e os balões saem nesse rerun (`session_state["_enviado"]`).
- **CSS enxuto:** regras comuns a todos os cards saem uma vez em `PICK_CSS`
  (`[class*="st-key-pk"]`); por card vai só altura, foto, cartel/idade e cores. Cada toque
  reenvia esse CSS.

## Temas

`THEMES` em `app.py`, selecionável no Admin, persistido em `config.tema`.
Oito: `fightnight`, `ufc`, `dwcs`, `noche`, `numbered`, `cinturao`, `ouro`, `especial`.

`noche`, `numbered`, `fightnight` e `cinturao` têm `hero_art` — um hero em SVG renderizado por
`components.html`. `ufc` e `dwcs` ainda usam o hero antigo em CSS.

- `"hero_full": True` (fightnight, cinturao): hero de ponta a ponta, colado no topo
  (`_HERO_FULL_CSS` + marcador `.fn-hero-mark`). O tema pinta a página numa cor só e o hero
  termina exatamente nela.
- `cinturao` (eventos numerados): o cinturão é **vetor** (`CINTO_SVG`, gerado por `_oct`,
  `_placa_lateral`, `_tacha`, `_ponta`), modelo "legacy": placa octogonal com aro cromado, faixa
  dourada com "UVR" gravado em bronze, placas laterais, rebites e pontas. Coordenadas 1000x340,
  centro (500,170). Nítido em qualquer tela (a versão em imagem ficava borrada no celular). No
  celular tem 720-760px, mais largo que a tela. Preto + ouro; vermelho só na costura, nos filetes
  de "BOLÃO", no filete do título e na tag da luta principal. Usa `sel_a/sel_b/sel_glow/sel_leg`
  para o card escolhido em ouro.
- `ouro`: mesmo hero do `cinturao` (faixa preta), mas a **página é ouro fosco** e o **preto marca
  a escolha** (card, chip do bônus, botão). Texto direto sobre o ouro fica escuro; painéis
  (ranking, campos, histórico, popover do bônus) viram placas pretas. Sem brilho/gradiente
  metálico forte de propósito — é o que deixava brega.
- Cores dos cards de escolha (palpite e bônus) saem do dicionário `PK` na aba Palpitar; um tema
  troca qualquer uma pela chave `"pick"` (só o `ouro` usa). Sem `"pick"`, tudo fica como antes.

- `noche` usa textura em base64; `numbered` e `fightnight` usam `feTurbulence` procedural (mais leve).
- `fightnight` funde as bordas no fundo da página (`#08090B`) para o hero não parecer imagem colada.

- `especial` (UFC 335, cinturão BMF): **uma cor base só**, azul `#3D7BFF` (claro `#8FB3FF`, escuro
  `#1B3F9E`, fundo `#04060C`) em toda a interface. O **único dourado da página é o cinturão**
  (`CINTO_BMF`, de `_cinto_bmf_svg`): couro com textura e costura dourada, placas laterais "UFC"/"335",
  placa central de campo preto com BMF em ouro, anel de 24 pedras (`_perimetro_oct`) piscando e um
  reflexo de luz passando. Não colocar outra cor de destaque: é o contraste azul × ouro que faz o
  cinturão saltar. Até as fichas V/D (`.hx-v/.hx-d`) seguem o azul.
  **`hero_art` é uma função** (`hero_especial(lutas, cfg, tema)` → `(html, altura)`): monta o hero
  do banco — cinturão em destaque, luta `ordem` 1 num face-off (fotos cortadas e fundidas no centro,
  sobrenomes vazados gigantes atrás, VS pulsando), `ordem` 2 numa placa de vidro, o resto num
  letreiro, e contagem até `config.fechamento`. Textos do evento em `hero_info`; apelidos em
  `APELIDOS`. Altura fixa em px (somada no `H`): mexeu em altura de seção no CSS, mexe no `H`.
  Medido em 320/390/1280px. Se a função falhar, cai no hero do cinturão. Qualquer tema pode usar
  `hero_art` função do mesmo jeito.

Fallback de tema é `dwcs` (não `ufc`) — é o que mais roda.

## Importador ESPN

`_buscar_card_espn(evid)` no Admin. Cadeia:

```
sports.core.api.espn.com/v2/sports/mma/leagues/ufc/events/{id}
  → competitions[].$ref
    → competitors[].athlete.$ref
      → fullName, headshot.href, flag.href, citizenship, dateOfBirth
```

Idade: guarda `dateOfBirth` cortado em `AAAA-MM-DD` em `nasc_1/nasc_2` (`migracao_idade.sql`) e
calcula na hora (`fmt_idade`), então não envelhece no banco. Aparece junto do cartel embaixo do
nome ("28-4 · 38 anos"; a idade em vermelho, cor em `PK["idade"]`). "Atualizar cartéis" também preenche, sem zerar palpites.

"📊 Atualizar cartéis" casa pelo nome e também **atualiza foto e bandeira** (a ESPN às vezes só põe
a foto dias depois). Troca só quando a ESPN mandou uma diferente; foto que não é `espncdn.com`
(colada à mão no CSV) não é sobrescrita, e foto vazia da ESPN não apaga a atual.

Foto: atleta novo às vezes vem **sem `headshot`** no perfil, mas a imagem já existe no CDN pelo ID
(`a.espncdn.com/i/headshots/mma/players/full/{id}.png`). `_foto_por_id` monta esse link e só usa
se um HEAD responder imagem (404 = ainda não tem). Foi o caso do Asaf Chopurov (5454811).

A ESPN **já entrega a bandeira pronta** em `flag.href`
(`https://a.espncdn.com/i/teamlogos/countries/500/usa.png`). Se faltar, montar pelo
`citizenship` minúsculo. Não usar emoji de bandeira: Chrome no Windows não renderiza.

A ESPN lista prelim → main; o importador **inverte**. O CSV não tem foto nem bandeira.

## Resultados automáticos (ESPN)

Sem servidor nem cron: o próprio app sincroniza. A aba Ranking é um `@st.fragment(run_every=60)`
que chama `sincronizar_espn()`; a consulta à ESPN (`espn_resultados`, `st.cache_data(ttl=60)`) é
compartilhada entre visitantes, então a ESPN é chamada no máximo 1x/min por evento, e só enquanto
alguém está com o site aberto. Nomes de atleta ficam em cache de 1 dia (`_espn_nome_atleta`).

- `config.espn_evento` (ID) e `config.espn_auto` (liga/desliga), via `migracao_espn_auto.sql`.
  O ID é gravado sozinho no "IMPORTAR (ESPN)" e no "Atualizar cartéis"; também dá pra colar no
  painel "📡 Resultados automáticos" do Admin, que tem o "Sincronizar agora".
- Luta encerrada = `status.type.completed`; vencedor = `competitors[].winner`. Encerrada sem
  vencedor vira `Empate` (empate e no contest dão 0 pts igual).
- Casa a luta por qualquer um dos dois nomes, sem acento/caixa (`_norm_nome`). Se o nome do
  vencedor vier diferente do banco, deduz pelo outro lado.
- **Só preenche luta sem resultado.** O que o admin marcou à mão nunca é trocado. Para corrigir
  um resultado da ESPN, é só marcar no Admin.
- **Admin acompanha o banco:** os campos de resultado guardam em `_res_db_{lid}` o valor do banco
  da última renderização; se o banco mudou (ESPN ou outro aparelho), o campo é reescrito. O
  "SALVAR TUDO" só grava as lutas que o admin alterou naquela tela, então uma tela velha não
  apaga resultado recém-sincronizado. `📡 ESPN` no rótulo = resultado igual ao da ESPN
  (`casar_espn` sobre o cache de `espn_resultados`).
- A rede das sessões do Claude bloqueia a ESPN: teste com o `supabase.py` falso interceptando
  `urllib.request.urlopen` com respostas no formato da core API.

## Ranking em imagem (pro grupo)

Admin → "📸 Ranking em imagem": gera um JPEG 1080px com `gerar_imagem_ranking` (Pillow, que já
vem com o Streamlit) e oferece prévia + download. Dois modelos em `ESTILOS_IMG`: `dourado`
(evento numerado; padrão quando o tema é ouro/cinturao/numbered) e `preto` (Fight Night).

- Desenha em 2x e reduz com LANCZOS (bordas lisas). Grão no fundo, por isso JPEG e não PNG.
- Fontes (Anton, Barlow, Barlow Condensed) baixadas do GitHub do Google Fonts uma vez para
  `/tmp/uvr_fontes` (`_baixar_fontes`, `st.cache_resource`); sem rede cai na fonte padrão.
- O "º" da Anton parece um 0: `posicao()` desenha o número na Anton e o º na Barlow.
- Título/rótulo se ajustam: com luta sem resultado vira "RANKING PARCIAL" / "LIDERANDO".
- **"📲 Enviar no WhatsApp"** (`botao_whatsapp`): Web Share API com a imagem + legenda. O iframe
  do `components.html` não tem `allow="web-share"`, então o `share` roda em `window.parent`
  (mesma origem; o toque no iframe vale como gesto). Sem suporte (computador) baixa a imagem e
  abre `wa.me` com a legenda. Postar sozinho em grupo não existe de graça (API Business é paga).
- `st.download_button` mora em `stDownloadButton`, que os temas não estilizam: tem regra própria
  no CSS global (sem ela fica branco no branco).

## Deploy

GitHub → Streamlit Cloud redeploya sozinho. Não há CI.
Migrações de banco são arquivos `migracao_*.sql` aplicados à mão no Supabase.

## Fluxo de trabalho

- **Merge na `main` e push estão autorizados sem perguntar** (o dono pediu: "pode subir, sempre pode").
  Fluxo: branch → teste local → commit → merge → push → avisar o que subiu. Migração que só
  adiciona coluna vai junto; qualquer coisa que apague ou zere dados no banco ainda pede confirmação.
- **O site é usado principalmente no celular.** Desenhar a UI primeiro para 375px e testar também
  em 320px. O Streamlit empilha `st.columns` abaixo de 640px; a linha do palpite usa
  `:has([class*="st-key-pk"])` para manter os lutadores lado a lado.
- Teste local sem tocar no Supabase: rodar uma cópia do `app.py` com um módulo `supabase.py` falso
  ao lado (devolve dados fixos) e um `secrets.toml` falso.

## Convenções

- Comentários e interface em português; nomes de variáveis sem acento.
- `app.py` é arquivo único e assim deve continuar — é o que o dono consegue subir pelo navegador.
- Mudança de UI: **testar junto com o CSS global**, nunca isolada. O jeito confiável é subir o
  Streamlit e **medir no DOM** (position computado, bounding box), não olhar print.

## Pendências

- Heros em SVG para `ufc` e `dwcs` (ainda nos antigos)
- Tabela de ranking: pódio para os 3 primeiros
- FOTN/POTN ainda são `selectbox`; poderiam virar cards clicáveis
- Aba VAR nunca recebeu tratamento de design
