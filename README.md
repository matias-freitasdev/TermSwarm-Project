# TermSwarm

Terminal gráfico nativo para Linux com **sessões independentes de shell**, feito em
Python 3 + GTK 3 + PyGObject + VTE 2.91. Cada sessão tem seu próprio PTY, shell,
diretório de trabalho, histórico de rolagem e estado; trocar de sessão não reinicia
nem suspende o que está rodando nela. Não usa Electron, Node, tmux nem serviços
externos.

A interface é em português e usa uma barra lateral cinza-escura com seleção em roxo
escuro, área de terminal ocupando o restante da janela e preferências visuais
persistidas em JSON.

## Ambiente verificado

| Item | Versão / observação |
| --- | --- |
| Sistema | Linux Mint 22.3 Xfce (base Ubuntu 24.04) |
| Kernel | 6.8.0-146-generic |
| Sessão gráfica | X11, `DISPLAY=:0.0` |
| Python | 3.12.3 |
| PyGObject | 3.48.2 |
| GTK | 3.24.41 |
| VTE | 0.76.0 (API 2.91) |
| GLib | 2.80.0 |
| Bash | 5.2.21 |
| fish | usado para validar o fallback de diretório atual via `/proc` |
| zsh | não instalado no ambiente; o shim é gerado, mas o teste opcional de sintaxe foi pulado |

Dependências do sistema (já presentes em uma instalação padrão do Linux Mint; não
é necessário `pip install` para executar o TermSwarm):

```bash
sudo apt install python3 python3-gi python3-gi-cairo \
                 gir1.2-gtk-3.0 gir1.2-vte-2.91
```

`fonts-jetbrains-mono` é opcional: é a fonte padrão e há fallback automático do
Pango caso não esteja instalada. O ambiente foi verificado em X11; Wayland puro não
foi testado (o GTK 3 também funciona via XWayland, mas isso não foi validado aqui).

## Como executar

Sem instalar nada, a partir da pasta do projeto:

```bash
./app.py
```

Opções:

```bash
./app.py --help      # ajuda
./app.py --version   # TermSwarm 0.1.0
./app.py --debug     # log detalhado em stderr
```

O TermSwarm exige uma sessão gráfica (`DISPLAY` ou `WAYLAND_DISPLAY`), recusa-se a
rodar como `root` e verifica as dependências GTK/VTE antes de abrir a janela.

### Instalação local (por usuário)

```bash
./install.sh
```

O instalador **não usa sudo** e grava apenas no diretório do usuário:

- `~/.local/bin/termswarm` — link simbólico para `app.py`;
- `~/.local/share/applications/io.github.termswarm.TermSwarm.desktop` — entrada no menu;
- `~/.local/share/icons/hicolor/scalable/apps/termswarm.svg` — ícone.

Depois, execute `termswarm` (se `~/.local/bin` estiver no `PATH`) ou procure
“TermSwarm” no menu de aplicativos. Para remover:

```bash
./install.sh --uninstall
```

A desinstalação remove o launcher, o `.desktop` e o ícone, mas preserva as
preferências. O projeto pode ser movido ou apagado depois; nesse caso, rode
`./install.sh` novamente a partir do novo local (ou `--uninstall` antes de apagar).

## Recursos

- **Sessões independentes:** cada “Terminal N” tem PTY, shell, `cwd`, scrollback e
  estado próprios. Processos em primeiro plano continuam rodando ao trocar de
  sessão.
- **Numeração monotônica:** na mesma execução, “Terminal 1”, “Terminal 2”… nunca
  reutiliza um número apagado. Ao reiniciar o TermSwarm, começa em “Terminal 1” e
  nenhuma sessão é restaurada.
- **Barra lateral:** título “Terminais”, botão `+`, lista com rolagem vertical,
  linhas com ícone, nome, diretório atual e indicador discreto de atividade,
  seleção em roxo escuro e divisória de largura arrastável.
- **Diretório atual:** o shell integrado emite OSC 7 a cada prompt (Bash via
  `--rcfile` temporário; zsh via shim de `ZDOTDIR`), sem modificar `~/.bashrc` nem
  `~/.zshrc`. Para outros shells (fish, dash etc.) há fallback consultando
  `/proc/<pid>/cwd` a cada 1,5 s.
- **Fechamento com confirmação:** o ícone de lixeira abre um diálogo nomeando o
  terminal e avisando que os processos serão encerrados. “Cancelar” (padrão, ou
  `Esc`) não altera nada; “Encerrar” mata apenas aquela sessão.
- **Aparência:** popover “Aa” no cabeçalho para tamanho da fonte e linhas de
  histórico; atalhos de fonte; divisória arrastável; largura, tamanho da janela e
  estado maximizado persistidos.
- **Preferências:** `~/.config/termswarm/settings.json` (ou
  `$XDG_CONFIG_HOME/termswarm/settings.json`), gravado de forma atômica e somente
  com as chaves visuais:

  ```json
  {
    "sidebar_width": 264,
    "font_family": "JetBrains Mono",
    "font_size": 11,
    "scrollback_lines": 10000,
    "window_width": 1120,
    "window_height": 720,
    "window_maximized": false
  }
  ```

  Valores inválidos ou fora dos limites são normalizados na leitura. Nenhuma
  informação de sessão, PID ou comando é armazenada. `font_family` é validada e
  aplicada a partir do JSON; a interface ajusta tamanho da fonte e histórico.

## Atalhos

| Atalho | Ação |
| --- | --- |
| `Ctrl+Shift+T` | Nova sessão |
| `Ctrl+Tab` | Próxima sessão (circular) |
| `Ctrl+Shift+Tab` | Sessão anterior (circular) |
| `Ctrl+1`, `Ctrl+2`, `Ctrl+3` | Seleciona a 1ª, 2ª ou 3ª sessão da barra lateral |
| `Ctrl+W` | **Contextual:** no prompt do shell, abre o diálogo de encerramento; com um trabalho/TUI em primeiro plano, repassa o atalho ao programa |
| `Ctrl+Shift+W` | Abre o diálogo de encerramento da sessão ativa, independentemente do processo em primeiro plano |
| `Ctrl+Shift+C` | Copia a seleção para a área de transferência e para a seleção primária |
| `Ctrl+Shift+V` | Cola a área de transferência (com bracketed paste quando o programa suporta) |
| `Ctrl+=` / `Ctrl++` | Aumenta a fonte |
| `Ctrl+-` | Diminui a fonte |
| `Ctrl+0` | Restaura a fonte para 11 pt |
| `Esc` | Cancela o diálogo de encerramento |

O `Ctrl+W` contextual compara o grupo de processos em primeiro plano do PTY
(`tcgetpgrp`) com o grupo do shell: se forem iguais, o shell está no prompt e o
atalho abre o diálogo; caso contrário (`cat`, `nano`, `less`, `top` etc.), ele é
entregue ao programa. Também há menu de contexto com “Copiar” e “Colar”.

## Arquitetura

```
app.py                      ponto de entrada executável
install.sh                  instalação/remoção local por usuário
packaging/termswarm.desktop modelo da entrada de menu
requirements.txt            dependências do sistema documentadas
requirements-dev.txt        pytest (somente testes)
pytest.ini                  configuração dos testes
src/
  main.py                   CLI, checagens de root/DISPLAY/GI
  application.py            Gtk.Application, sinais Unix, CSS, runtime dir
  paths.py / version.py     caminhos e versão
  config/
    settings.py             Settings, padrões, validação e limites
    storage.py              leitura/gravação atômica do JSON
  terminal/
    shell_integration.py    ambiente, rcfile temporário do bash, shim do zsh
    terminal_session.py     widget VTE, PTY, OSC 7, fallback de cwd, fg check
    session_manager.py      criação, numeração, seleção, fechamento, shutdown
    process_manager.py      coleta e encerramento assíncrono via /proc + GLib
    cwd_tracker.py          parser de URI OSC 7 e formatação com ~
  ui/
    main_window.py          janela, cabeçalho, atalhos, popover, paned, fechamento
    sidebar.py / session_item.py  lista de sessões, linhas, indicador de atividade
    terminal_view.py        página com VTE, scrollbar e menu de contexto
    dialogs.py              diálogo de confirmação e erros
    theme.py / icons.py     carga de CSS e cache de ícones SVG
  resources/
    styles/theme.css        tema escuro/roxo
    icons/*.svg             ícones
tests/                      testes automatizados (pytest)
```

Fluxo resumido:

1. `TermSwarmApplication.do_startup` carrega as preferências, instala o CSS, cria um
   diretório temporário privado `/tmp/termswarm-*` para os arquivos de integração
   do shell e registra handlers de `SIGTERM`, `SIGINT` e `SIGHUP` no laço GLib.
2. `MainWindow` monta o cabeçalho (`Gtk.HeaderBar` com título, “Aa” e controles) e
   um `Gtk.Paned` com a barra lateral e um `Gtk.Stack` de páginas de terminal.
3. `SessionManager` cria cada `TerminalSession`; o VTE abre o PTY e executa o shell
   do usuário (`$SHELL` ou shell do passwd), com `TERM=xterm-256color`,
   `COLORTERM=truecolor`, `TERMSWARM=1` e
   `TERMSWARM_SESSION_ID=<id-da-execução>-<número>`.
4. O OSC 7 emitido pelo shell atualiza o diretório na barra lateral; o VTE trata
   renderização, cores, Unicode, redimensionamento e scrollback.
5. Alterações visuais atualizam a interface imediatamente e são gravadas com
   debounce de 400 ms; ao fechar, as preferências são salvas novamente.
6. No fechamento da janela ou por sinal, o `SessionManager` encerra todas as
   sessões e só então a janela é destruída e a aplicação termina, removendo o
   diretório temporário.

## Gerenciamento de processos e riscos

Cada shell iniciado pelo VTE é líder de sessão e de grupo de processos. A coleta
de alvos de uma sessão combina quatro critérios:

1. **Raiz:** PID do shell + horário de início (`starttime` de `/proc/<pid>/stat`)
   conferem, e o processo não é zumbi — isso evita matar um PID reutilizado.
2. **Descendentes:** percorre `ppid` a partir das raízes vivas.
3. **Mesma sessão/grupo:** processos cujo `session` ou `pgrp` pertence a uma raiz
   viva.
4. **Tag de ambiente:** processos cujo `/proc/<pid>/environ` contém
   `TERMSWARM_SESSION_ID` com o token de alguma sessão sendo encerrada. Isso
   alcança processos que fizeram `setsid`, foram adotados pelo init ou ficaram
   órfãos, desde que tenham herdado a variável.

O encerramento é assíncrono (sem bloquear a interface), com reavaliação a cada
50 ms para capturar processos criados durante a limpeza:

1. `SIGTERM` em todos os alvos da sessão (ou de todas as sessões, no fechamento
   geral).
2. `SIGHUP` apenas nos shells principais, e somente quando não restam outros
   processos da sessão (assim um agente em primeiro plano recebe `SIGTERM` e tem
   chance de encerrar com calma).
3. Após 2 s de carência, `SIGKILL` em quem ainda restar; aguarda até 1 s e
   registra eventuais sobreviventes.
4. Ao apagar uma sessão, só os alvos daquela sessão são sinalizados. Ao fechar a
   janela ou receber `SIGTERM`/`SIGINT`/`SIGHUP`, todas as sessões são encerradas
   antes de a aplicação sair; o diretório temporário é removido. Quando a última
   sessão termina naturalmente (`exit`), a aplicação faz a mesma varredura e sai.

Riscos e limites conhecidos:

- **`setsid` + ambiente limpo:** um processo que cria nova sessão, apaga o
  ambiente (por exemplo, `env -i`) e fica órfão depois que o shell/pai morre não é
  mais detectável por nenhum dos critérios. O `TERMSWARM_SESSION_ID` só ajuda
  enquanto a variável for preservada. Um daemon `setsid` que mantém a tag **é**
  encerrado (coberto pelos testes).
- **`SIGKILL` no próprio TermSwarm, queda de energia ou falha catastrófica:** não
  há como executar limpeza nesses casos; processos filhos podem ficar órfãos. O
  TermSwarm trata fechamento normal da janela, `SIGTERM`, `SIGINT` e `SIGHUP`.
  Não há recuperação de sessões após queda, por decisão de escopo.
- **Processos não cooperativos ou inacessíveis:** um processo em estado
  uninterruptible (`D`) pode não morrer nem com `SIGKILL`; processos de outro
  usuário não são nossos alvos. Se algum alvo resistir, ele é registrado em log
  (`remaining`) em vez de ser silenciosamente ignorado.
- **Serviços externos:** se um comando da sessão registrar algo em `systemd
  --user`, `cron`, `at` etc., esse serviço passa a pertencer ao gerenciador
  externo, não à sessão, e não é alvo do encerramento.
- **Reutilização de PID:** sinais só são enviados se o `starttime` ainda
  corresponder ao processo coletado; zumbis e PIDs 0/1 ou o próprio TermSwarm
  nunca são sinalizados.

## Etapas de verificação realizadas

1. **Ambiente e inicialização:** conferência de versões (Python, PyGObject, GTK,
   VTE, GLib, Bash), `./app.py --help`, `--version`, recusa sem `DISPLAY`
   (código de saída 1) e revisão da recusa de execução como root, além de logs
   sem erros de CSS ou tracebacks.
2. **Interface:** capturas de tela em X11 cobrindo layout, tema, cabeçalho, barra
   lateral, popover “Aa”, menu de contexto e diálogo de confirmação.
3. **Sessões e ciclo de vida:** criação por `+` e `Ctrl+Shift+T`, numeração
   monotônica (1, 2, 3 → apagar 2 → próximo é 4), nova execução começando em 1,
   troca por `Ctrl+Tab`/`Ctrl+Shift+Tab`/`Ctrl+1..3`, saída natural escolhendo
   vizinha (próxima ou anterior) e fechamento do app quando a última sessão sai.
4. **Terminal e preservação de estado:** cores ANSI, Unicode, `ls --color`,
   scrollbar sobreposta em saída longa, `top`, `less`, `nano 7.2` mantendo estado
   ao alternar de sessão, redimensionamento do PTY conferido com `stty size`.
5. **Diálogo e encerramento por sessão:** `Ctrl+Shift+W` e lixeira abrem o
   diálogo; `Esc`/“Cancelar” não altera nada; “Encerrar” mata o shell alvo e um
   filho `disowned` (`sleep`), mantendo as outras sessões intactas. Confirmado
   também o `Ctrl+W` contextual: no prompt abre o diálogo; em `cat` é repassado;
   no `nano` abre a busca do próprio editor.
6. **Copiar/colar e preferências:** seleção com mouse, copiar/colar por atalho e
   menu, colagem com bracketed paste; fonte 11 → 13 → 11, `Ctrl+0`, histórico
   10000 → 25000, largura da barra (264 → 338) e janela redimensionada; recarga
   do app restaurando os valores. Verificado também que encolher a janela para
   900×600 não salva uma largura espremida da barra e que voltar ao tamanho maior
   restaura a largura escolhida.
7. **Fechamento completo:** fechamento pela janela (`wmctrl -i -c`) e `SIGTERM`
   do aplicativo, com filhos obedientes ao `TERM` (mortos em ~130 ms), filho que
   ignora `TERM` (`trap "" TERM` — morto após a carência, ~2,1 s) e daemon
   `setsid` com a tag (morto); um processo `setsid` sem relação e outro com tag
   diferente permaneceram vivos. Aplicativo encerrado, nenhum shell restante e
   `/tmp/termswarm-*` removido.
8. **Shells:** Bash real em PTY emitindo OSC 7 antes do `PROMPT_COMMAND` do
   usuário (formas string e array preservadas); fish iniciado com atualização de
   `cwd` via fallback `/proc`. O shim do zsh é gerado, mas não foi executado ao
   vivo porque o zsh não está instalado.
9. **Instalação:** `./install.sh`, validação do `.desktop` com
   `desktop-file-validate`, abertura pelo menu com `gtk-launch`, execução de
   `~/.local/bin/termswarm --version`, `--uninstall` e reinstalação.

## Testes automatizados

```bash
python3 -m pip install --user -r requirements-dev.txt   # se pytest não estiver instalado
python3 -m pytest
```

Resultado da última execução neste ambiente:

```
91 passed, 1 skipped in 8.09s
```

O teste pulado é o de sintaxe dos arquivos do zsh, que só roda se `zsh` estiver
instalado. Os testes cobrem:

- `tests/test_settings.py` — padrões, limites, normalização e serialização;
- `tests/test_storage.py` — caminhos XDG, JSON atômico, permissões `0600`,
  arquivos ausentes/corrompidos/inválidos e falha de gravação sem exceção;
- `tests/test_cwd_tracker.py` — parser de OSC 7 (percent-encoding, Unicode,
  inválidos) e abreviação de `~`;
- `tests/test_shell_integration.py` — detecção de shell, conteúdo dos arquivos
  gerados, sintaxe do rcfile e testes reais com Bash em PTY (OSC 7, `PROMPT_COMMAND`
  string/array, ambiente e `cd /tmp`);
- `tests/test_process_manager.py` — parsing de `/proc` sintético, coleta por
  árvore/sessão/tag, proteção por `starttime`, zumbis, e encerramentos reais:
  sessão bem-comportada, sessão que ignora `SIGTERM` (forçada após a carência),
  daemon `setsid` órfão com tag, processos sem relação ou com outra tag que não
  podem ser tocados, e sessão inexistente;
- `tests/test_session_manager.py` — registro dos sinais GObject do gerenciador.

Os testes de processos usam subprocessos reais e um `GLib.MainLoop`; ao final não
deixam processos `sleep` nem shells órfãos.

## Medições de memória

Medição real nesta máquina (Linux Mint 22.3, X11), com a janela padrão 1120×720,
após abrir o app e criar sessões com `Ctrl+Shift+T`. “RSS” é a soma dos residentes
reportados por `/proc/<pid>/status`; “PSS” é a soma de `Pss` em
`smaps_rollup`, que divide bibliotecas compartilhadas entre processos e é a
medida mais representativa. Os valores dos shells incluem o custo do Bash com o
`.bashrc` real do usuário (nvm, cargo, `JAVA_HOME` etc.).

| Sessões | App RSS | App PSS | Shells RSS | Shells PSS | Total RSS | Total PSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 69,8 MB | 28,0 MB | 9,8 MB | 6,5 MB | 79,6 MB | 34,5 MB |
| 3 | 70,1 MB | 28,2 MB | 29,5 MB | 18,9 MB | 99,6 MB | 47,1 MB |
| 6 | 70,7 MB | 28,8 MB | 59,0 MB | 37,2 MB | 129,8 MB | 66,0 MB |
| 6 + histórico | 72,5 MB | 30,6 MB | 59,0 MB | 37,2 MB | 131,5 MB | 67,7 MB |

“6 + histórico” é depois de rodar `seq 1 2000` em cada uma das seis sessões
(12 mil linhas no total, dentro do scrollback padrão de 10 mil linhas por
sessão). O processo da aplicação cresce pouco (≈ 2,7 MB de RSS e ≈ 2,6 MB de PSS
ao passar de 1 para 6 sessões com histórico); o custo adicional vem
principalmente de um processo Bash por sessão.

No fechamento dessa mesma execução de 6 sessões pela janela, o app terminou em
**422 ms**, sem nenhum shell remanescente. São números de uma única medição, não
um benchmark; consumo varia com o shell, o `.bashrc` e o conteúdo rolado.

## Limitações e escopo

- Não restaura sessões após fechar ou reiniciar; toda execução começa com
  “Terminal 1”.
- Sem split panes, plugins, editor próprio, automação de agentes, API keys, chat
  próprio ou renomeação automática de terminais.
- Apenas os três primeiros terminais têm atalho direto (`Ctrl+1/2/3`), conforme
  especificado; os demais são acessados pela barra lateral, `Ctrl+Tab` e
  `Ctrl+Shift+Tab`.
- O diretório atual em shells diferentes de Bash/Zsh depende do fallback de
  polling de `/proc` (atraso de até ~1,5 s).
- A integração de `cwd` e o encerramento dependem de `/proc` do Linux; o
  TermSwarm é destinado a Linux.
