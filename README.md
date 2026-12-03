# praticas-iv

## Aplicação

Instale as dependencias e inicie a API e o dashboard:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn src.api.app:app --reload
```

Configure `DATABASE_URL` ou as variaveis `PGHOST`, `PGDATABASE`, `PGUSER` e
`PGPASSWORD` no arquivo `.env`. A API aplica o esquema na inicializacao. Abra
`http://127.0.0.1:8000`, crie sua conta e selecione uma propriedade antes de cadastrar dados.

O repositório separa a API REST (`src/api`) da interface estática (`src/web`).
As contas são armazenadas em `usuario`, com senhas derivadas por scrypt e sessão
em cookie HttpOnly. Defina `SESSION_SECRET` no `.env` para manter as sessões
válidas após reiniciar o servidor. Em produção, configure também
`COOKIE_SECURE=true` para exigir HTTPS no cookie. A migração de usuários é
`migrations/002_create_usuarios.sql`.
Cada usuario pode vincular varias propriedades existentes ainda sem vinculo.
Essa associacao fica em `usuario_propriedade`, criada pela migracao
`migrations/003_link_usuarios_propriedades.sql`; dados de propriedade e suas
operacoes ficam restritos as propriedades vinculadas ao usuario autenticado.
Ao entrar, uma conta com uma propriedade abre o painel diretamente; contas com
varias propriedades escolhem qual abrir. Novas propriedades importadas ficam
disponiveis para vinculo na tela de selecao.

Os cadastros usam seletores separados de ano e mes, e as tabelas sao paginadas
em 10 registros. Na tela **Upload de arquivos**, envie um arquivo por vez ou
selecione varios. `Entrada_Produtor.xls`, `Custos_Produtor.xls` e
`CEPEA_*.csv`/`CEPEA_*.xls` sao processados individualmente; os arquivos de
producao e custos podem ser importados sem o outro. Cada arquivo pode ter ate
20 MB. Os arquivos sao removidos apos uma importacao bem-sucedida; se ela
falhar, permanecem disponiveis para nova tentativa.
