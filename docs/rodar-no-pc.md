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
| Instalar ou atualizar o firewall do editor (pede sudo) | `scripts/rodar-local.sh isolar` |
| Conferir o que o container alcança | `scripts/rodar-local.sh testar-rede` |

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

## Firewall do editor

O container fica na rede `br-editor` (nome fixo no `docker-compose.local.yml`). Uma tabela própria do nftables (`inet editor_isolado`, em `scripts/rede/editor-isolado.nft`) bloqueia as conexões que o container abre para:

- o próprio PC, em qualquer endereço (nginx, ssh, rpcbind, Tailscale e o resto);
- a rede de casa (roteador e outros aparelhos), o Tailscale (`100.64.0.0/10` e `fd7a:115c:a1e0::/48`), as redes do Docker, o link-local e o multicast.

A internet segue liberada (Drive e Google), e as respostas para o PC também: o Funnel entra porque quem abre a conexão é o PC. A tabela não mexe no ufw nem nas regras do Docker.

- `scripts/rodar-local.sh isolar` confere a sintaxe da tabela, copia para `/etc/editor-reels/` (cópia do root: o arquivo do repositório é editável sem sudo) e instala o `editor-reels-isolado.service`, que carrega a tabela no boot antes do Docker. Mudou o `.nft`? Rode `isolar` de novo: ele troca a tabela com `reload`, sem janela aberta.
- Falha fechada: o Docker exige o serviço (`RequiredBy=docker.service`). Se a tabela não carregar no boot, o Docker não sobe (nem o editor, nem os outros containers do PC). Pelo mesmo motivo, `systemctl stop` ou `restart` no serviço para ou reinicia o Docker junto.
- `scripts/rodar-local.sh testar-rede` tenta, de dentro do container, o nginx, o ssh e o rpcbind do PC, o PC pelo IP de casa, pela rede padrão do Docker e pelo Tailscale, o roteador e o link-local (todos têm que falhar), e o Drive (tem que conectar). Sai com erro se algo estiver fora do esperado. O ssh e o rpcbind já são barrados pelo ufw; quem prova a tabela são as sondas da porta 80.
- `ligar`, `reiniciar` e `estado` avisam quando o firewall não está ativo.
- Tirar o firewall por um instante (só para diagnóstico, sem parar o Docker): `sudo nft delete table inet editor_isolado`. Para voltar: `sudo systemctl reload editor-reels-isolado`.
- DNS: o resolvedor do Docker no container consulta pelo `127.0.0.53` do PC (systemd-resolved), fora da tabela. Se um dia o PC passar a usar um DNS na rede de casa direto no `/etc/resolv.conf` (sem o systemd-resolved), o DNS do container cai e o `testar-rede` acusa no Drive.

## Se o PC suspender

- A tampa só bloqueia a tela (`HandleLidSwitch=lock`) e o GNOME não suspende por inatividade.
- Se suspender no meio de um trabalho, o container congela junto. Na volta o ffmpeg continua de onde parou, mas uma chamada ao Drive que estava no meio tende a cair e o trabalho termina em erro (é só rodar de novo). Enquanto o PC dorme, o app recebe erro de conexão.
- O estado dos trabalhos fica na memória: sobrevive à suspensão, não sobrevive a reiniciar o container ou o PC.

## Cuidados

- Não use o Cloud Run e o PC na mesma pasta ao mesmo tempo: os dois gravam o mesmo `_editor/` no Drive. Desde a 0.4.4 a trava por pasta recusa o segundo editor, mas ela não é atômica (dois começos no mesmo segundo passam os dois).
- O container roda como o usuário `app` (uid 1000), sem capacidades (`cap_drop: ALL`), com `no-new-privileges` e com uma montagem só (a pasta de login). O Chromium das camadas segue com `--no-sandbox` (risco aceito no Cloud Run); a rede dele continua bloqueada pela rota do motor.
- Sem o firewall do editor, o container alcança o nginx do PC (porta 80, pelo gateway do Docker e pelo IP de casa), o roteador e a rede de casa, e os aparelhos do Tailscale sairiam como se fossem do PC. O ufw já barra o ssh (22) e o rpcbind (111). A rede do Chromium é bloqueada pelo motor, mas o Python e o ffmpeg dependem do firewall.
