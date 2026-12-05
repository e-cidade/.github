# Operação dos mirrors

Os mirrors são declarados em `mirrors/mirrors.json` e sincronizados pelo
workflow `Mirror sync`.

## Funcionamento

A execução agendada processa diariamente todos os mirrors habilitados.

Sem mudança no upstream, a execução termina sem criar commit, branch ou PR.

Com mudança, a automação:

1. verifica e atualiza as refs `upstream/*`, antes de tentar integrar a branch principal;
2. cria `sync/upstream-<branch>-<sha>`;
3. preserva o histórico do upstream;
4. reaplica a camada administrativa;
5. abre um PR para a branch principal.

PRs de sincronização devem usar merge commit.

## Execução manual

Inspeção:

    gh workflow run mirror-sync.yml --repo e-cidade/.github \
      -f mirror=dbseller -f dry_run=true

Sincronização real:

    gh workflow run mirror-sync.yml --repo e-cidade/.github \
      -f mirror=dbseller -f dry_run=false

Logs:

    gh run list --repo e-cidade/.github --workflow mirror-sync.yml
    gh run view RUN_ID --repo e-cidade/.github --log

## Pausar um mirror

Adicionar à entrada em `mirrors/mirrors.json`:

    "enabled": false

O mirror deixa de participar do agendamento, mas continua disponível para
execução manual.

A pausa ou reativação deve passar por PR.

## Conflitos

Conflitos funcionais fora dos arquivos administrativos interrompem a
integração na branch principal e exigem análise humana. As referências brutas
`upstream/*` já foram atualizadas e verificadas, sem alterar a branch principal.
Uma execução posterior também repara referências divergentes mesmo quando o
marcador da branch principal está atualizado; refs históricas não são apagadas.

Arquivos administrativos:

- `README.md`
- `CONTRIBUTING.md`
- `.github/PULL_REQUEST_TEMPLATE.md`
- `.github/ecidade-mirror.json`

Não resolver automaticamente conflitos no código do upstream.

## DCO nos mirrors

A automação valida o `Signed-off-by` dos commits locais não-merge,
comparando o e-mail da autoria com o trailer real do commit. Commits
ancestrais do SHA obtido da origem configurada e commits de merge são
isentos; o histórico importado jamais deve ser reescrito para adicionar DCO.
Branches arbitrárias do destino ou nomes/e-mails de autores não servem como
prova de origem.

O GitHub App DCO não suporta a exceção baseada em ancestralidade. Caso
reporte apenas commits importados, a revisão pode usar a opção de override
do App ou tratar esse check externo como informativo após verificar o DCO
local. Não aplicar a exceção a commits locais nem desativar o App nos
outros repositórios.

## Workflows upstream

`.github/workflows` do upstream não é publicado na branch principal do mirror.
Isso evita executar workflows externos no contexto da organização e-Cidade.
Workflows locais já versionados na branch de destino são restaurados a partir
da própria branch de destino, sem aceitar alterações do upstream nesses arquivos.

## Credenciais

A private key do GitHub App nunca deve ser registrada em commit, issue ou log.

Após trocar a chave:

    gh secret set MIRROR_APP_PRIVATE_KEY \
      --repo e-cidade/.github < nova-chave.pem

Depois, validar com uma sincronização real. O dry-run não autentica o App.

## Recuperação

A branch principal não deve receber force push.

Após um merge incorreto:

1. criar uma branch de recuperação;
2. executar `git revert -m 1 <merge-commit>`;
3. abrir PR;
4. revisar e fazer merge normalmente.

## Novo mirror

1. validar origem e mantenedor;
2. criar o destino vazio;
3. instalar o GitHub App de mirror;
4. cadastrar com `"enabled": false`;
5. executar o bootstrap manual;
6. validar histórico, README e refs;
7. adicionar a política em `governance.config.json`;
8. aplicar a governança;
9. habilitar o mirror.

Criação de Apps, secrets, inclusão de mirrors, resolução de conflitos e
recuperações continuam exigindo intervenção humana.
