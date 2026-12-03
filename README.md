# LACTOVISÃO

## Aplicação

Instale as dependencias e inicie a API e o dashboard:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn src.api.app:app --reload
```

Configure `DATABASE_URL` ou as variaveis `PGHOST`, `PGDATABASE`, `PGUSER` e
`PGPASSWORD` no arquivo `.env`. A API aplica o esquema na inicializacao. Abra
`http://127.0.0.1:8000` e crie sua conta para acessar o painel.

O repositório separa a API REST (`src/api`) da interface estática (`src/web`).
As contas são armazenadas em `usuario`, com senhas derivadas por scrypt e sessão
em cookie HttpOnly. Defina `SESSION_SECRET` no `.env` para manter as sessões
válidas após reiniciar o servidor. Em produção, configure também
`COOKIE_SECURE=true` para exigir HTTPS no cookie. A migração de usuários é
`migrations/002_create_usuarios.sql`.
Usuarios e propriedades tem relacao muitos-para-muitos em `usuario_propriedade`.
As migracoes `003_link_usuarios_propriedades.sql` e
`004_allow_shared_properties.sql` criam e habilitam essa relacao; dados e
operacoes ficam restritos as propriedades vinculadas ao usuario autenticado.
Depois do login, uma unica propriedade abre direto; se houver varias, aparece
um seletor simples antes do painel. A troca tambem pode ser feita pelo menu
suspenso no topo. A vinculacao de propriedades a usuarios so pode ser feita na
administracao; **Minha conta** mostra as propriedades vinculadas e os dados do usuario.
Na aba **Minha conta**, o usuario consulta seus dados, troca a propriedade ativa
e altera a senha informando a senha atual.
O painel administrativo integrado fica em `/admin` e na aba **Minha conta**.
Por ser uma demonstracao, qualquer usuario autenticado pode cadastrar
propriedades e vincula-las a usuarios cadastrados. Essa administracao e o unico
local para criar propriedades e alterar seus vinculos. A migracao
`migrations/006_remove_admin_role.sql` remove a coluna de permissao administrativa.

Os cadastros usam seletores separados de ano e mes, e as tabelas sao paginadas
em 10 registros. Na tela **Upload de arquivos**, envie um arquivo por vez ou
selecione varios. `Entrada_Produtor.xls`, `Custos_Produtor.xls` e
`CEPEA_*.csv`/`CEPEA_*.xls` sao processados individualmente; os arquivos de
producao e custos podem ser importados sem o outro. Cada arquivo pode ter ate
20 MB. Os arquivos sao removidos apos uma importacao bem-sucedida; se ela
falhar, permanecem disponiveis para nova tentativa.
