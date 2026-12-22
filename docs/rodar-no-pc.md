# Editor de Reels no PC (Tailscale Funnel)

A mesma imagem do Cloud Run rodando no PC do Kali, com mais CPU e memória, publicada por um endereço https fixo do Tailscale Funnel. O Cloud Run continua no ar como reserva para quando o PC estiver desligado.

- Endereço público: `https://neogen-thinkpad-t14s-gen-2i.tailc92c83.ts.net` (conector no app: `.../mcp`; saúde: `.../saude`).
- Arquivos: `docker-compose.local.yml` e `scripts/rodar-local.sh`. Ficam fora do git o `.env.pc` (segredos, permissão 600) e a pasta de login `~/.local/share/editor-reels/auth`.

## Dia a dia

| O quê | Comando |
|---|---|
| Ligar | `scripts/rodar-local.sh ligar` |
| Desligar | `scripts/rodar-local.sh desligar` |
| Logs | `scripts/rodar-local.sh logs` |
| Estado (container, saúde, Funnel) | `scripts/rodar-local.sh estado` |
| Regerar o `.env.pc` (segredo novo no Secret Manager) | `scripts/rodar-local.sh env` e depois `scripts/rodar-local.sh reiniciar` |

O container tem `restart: unless-stopped`: volta sozinho depois de reiniciar o PC, a não ser que tenha sido desligado com `desligar`. O Funnel foi ligado com `--bg` e também sobrevive ao reinício.

Imagem nova (depois de um merge): `docker build -t editor-reels:local .` e `scripts/rodar-local.sh reiniciar`. O compose não deve ser chamado direto: o script define o `EDITOR_AUTH_DIR` (a pasta de login).

## Recursos

- Até 6 CPUs e 12 GB de memória (o PC tem 8 threads e 30 GB). Sem swap além disso.
- A pasta de trabalho (`/tmp`) é um tmpfs de 6 GB dentro dos 12 GB, como o `/tmp` em memória do Cloud Run: os renders não gastam disco.
- Logs do Docker limitados a 3 arquivos de 20 MB.

## Tailscale

- Porta 443: Funnel (público) → `127.0.0.1:8090` (o editor). Nada mais do PC fica público.
- Porta 10000: code-server (`127.0.0.1:8080`), só no tailnet. Portas 8443 e 8447: `127.0.0.1:5173`, só no tailnet.
- Conferir: `tailscale funnel status`.

## Login do Google

O URI `https://neogen-thinkpad-t14s-gen-2i.tailc92c83.ts.net/auth/callback` precisa estar nos URIs de redirecionamento autorizados do cliente OAuth web (Console do GCP, projeto `neogen-editor-reels`, APIs e serviços → Credenciais). O estado do login fica em `~/.local/share/editor-reels/auth`, separado do bucket do Cloud Run: cada servidor pede o próprio login no app, com a mesma `JWT_CHAVE`.

## Se o PC suspender

- A tampa só bloqueia a tela (`HandleLidSwitch=lock`) e o GNOME não suspende por inatividade.
- Se suspender no meio de um trabalho, o container congela junto. Na volta o ffmpeg continua de onde parou, mas uma chamada ao Drive que estava no meio tende a cair e o trabalho termina em erro (é só rodar de novo). Enquanto o PC dorme, o app recebe erro de conexão.
- O estado dos trabalhos fica na memória: sobrevive à suspensão, não sobrevive a reiniciar o container ou o PC.

## Cuidados

- Não use o Cloud Run e o PC na mesma pasta ao mesmo tempo: os dois gravam o mesmo `_editor/` no Drive.
- O container roda como o usuário `app` (uid 1000), sem capacidades (`cap_drop: ALL`), com `no-new-privileges` e com uma montagem só (a pasta de login). O Chromium das camadas segue com `--no-sandbox` (risco aceito no Cloud Run); a rede dele continua bloqueada pela rota do motor.
- Risco novo em relação ao Cloud Run: o container alcança os serviços do PC que escutam em `0.0.0.0` pelo gateway do Docker (hoje: ssh na 22, nginx na 80 e rpcbind na 111). A rede do Chromium é bloqueada, mas o Python e o ffmpeg não.
