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
`COOKIE_SECURE=true` para exigir HTTPS no cookie. Todo o esquema, incluindo
usuarios e a relacao muitos-para-muitos `usuario_propriedade`, esta consolidado
em `migrations/001_create_lactovision_schema.sql`. Dados e operacoes ficam
restritos as propriedades vinculadas ao usuario autenticado.
Depois do login, uma unica propriedade abre direto; se houver varias, aparece
um seletor simples antes do painel. A troca tambem pode ser feita pelo menu
suspenso no topo. A vinculacao de propriedades a usuarios so pode ser feita na
administracao; **Minha conta** mostra as propriedades vinculadas e os dados do usuario.
Na aba **Minha conta**, o usuario consulta seus dados, troca a propriedade ativa
e altera a senha informando a senha atual.
O painel administrativo integrado fica em `/admin` e na aba **Minha conta**.
Por ser uma demonstracao, qualquer usuario autenticado pode cadastrar
propriedades e vincula-las a usuarios cadastrados. Essa administracao e o unico
local para criar propriedades e alterar seus vinculos. O esquema nao exige uma
coluna ou papel de administrador.

Os cadastros usam seletores separados de ano e mes, e as tabelas sao paginadas
em 10 registros. Na tela **Upload de arquivos**, envie um arquivo por vez ou
selecione varios. `Entrada_Produtor.xls`, `Custos_Produtor.xls` e
`CEPEA_*.csv`/`CEPEA_*.xls` sao processados individualmente; os arquivos de
producao e custos podem ser importados sem o outro. Cada arquivo pode ter ate
20 MB. Os arquivos sao removidos apos uma importacao bem-sucedida; se ela
falhar, permanecem disponiveis para nova tentativa.
 

# Modelos de Machine Learning

Neste projeto temos três fluxos de previsão implementados em `src/ml`:
preço CEPEA de Santa Catarina, volume de produção por propriedade e gastos
totais por propriedade. Cada fluxo filtra dados oficiais para treinamento,
avalia candidatos com validação temporal e salva o artefato e os resultados
tratados em arquivos separados.

## Visão geral

| Previsão | Alvo | Escopo do modelo | Artefato |
| --- | --- | --- | --- |
| CEPEA | `preco_medio` | Santa Catarina (`estado = 'sc'`) | `models/preco_cepea_sc.joblib` |
| Produção | `volume_litros` | Modelo global com séries agrupadas por propriedade | `models/volume_litros_global.joblib` |
| Custos | `custo_total` | Modelo global com séries agrupadas por propriedade | `models/custo_total_global.joblib` |

O código dos modelos e dos comandos de treinamento fica em `src/ml`. Os
artefatos `.joblib`, datasets tratados e relatórios EDA são gerados durante o
treinamento; os arquivos gerados podem mudar quando os dados ou o modelo são
atualizados.

## Dados, atributos e privacidade

Os treinamentos consultam o PostgreSQL e usam somente linhas oficiais
(`previsao = 0`). Previsões anteriores não voltam a ser usadas como observações
reais. Os modelos de produção e custos agrupam os dados por `id_propriedade`,
mas não usam esse identificador como atributo de entrada. Nos datasets
exportados, o identificador é substituído por um pseudônimo.

- **CEPEA:** prepara uma série mensal de Santa Catarina, identifica meses
  ausentes e os preenche com o último valor oficial conhecido. O dataset marca
  os meses preenchidos com `imputado`. Os atributos incluem defasagens de 1 a
  12 meses, sazonalidade mensal e índice temporal.
- **Produção:** cria atributos com defasagens de 1, 2, 3, 6 e 12 meses, mês do
  ano, índice temporal, litros por vaca e quantidade de vacas em lactação. Para
  cada propriedade, os três meses previstos usam a última quantidade oficial
  de vacas, sem alterar esse valor entre os horizontes. Lacunas mensais não
  são preenchidas artificialmente; amostras sem os históricos necessários são
  descartadas, e uma propriedade sem os lags recentes necessários impede a
  geração de previsões.
- **Custos:** `custo_total` é a soma de `custo_racao`,
  `custo_veterinario`, `custo_outros_insumos`, `custo_energia` e
  `custo_mao_de_obra`. Um componente `NULL` contribui com zero. Os atributos
  incluem lags mensais de `custo_total`, valores das categorias no mês de
  origem e atributos de calendário. Os componentes das linhas previstas ficam
  nulos; somente `custo_total` recebe o valor estimado.

Os datasets e relatórios EDA ficam em `data/processed`:

| Fluxo | Dataset tratado | Relatório EDA |
| --- | --- | --- |
| CEPEA | `preco_cepea_sc_tratado.csv` | `preco_cepea_sc_eda.json` |
| Produção | `producao_tratada.csv` | `producao_eda.json` |
| Custos | `custos_tratados.csv` | `custos_eda.json` |

## Treinamento e validação

As validações usam janelas temporais progressivas: não embaralham os meses e
separam dados futuros dos dados usados para ajustar cada fold. Os modelos
produzem previsões diretas para cada horizonte, de 1 a 3 meses. Isso permite
avaliar cada horizonte sem usar uma previsão anterior como se fosse um dado
observado.

| Fluxo | Candidatos comparados | Validação e critério |
| --- | --- | --- |
| CEPEA | Ridge, Random Forest e referência sazonal | 5 folds temporais; a seleção entre os modelos de ML usa RMSE por horizonte. |
| Produção | Ridge, Random Forest e persistência (último volume) | Até 3 folds, com janelas de teste de 3 meses e intervalo temporal entre treino e teste; seleção por RMSE médio por propriedade. |
| Custos | Ridge, Random Forest, persistência e sazonal (mesmo mês do ano anterior) | Até 3 folds, com janelas de teste de 3 meses e intervalo temporal entre treino e teste; seleção por RMSE médio por propriedade. Também são calculados MAE, RMSE, WAPE e sMAPE. |

As métricas ficam no artefato e no relatório de EDA. Os resultados dependem do
histórico disponível, das lacunas e das propriedades presentes no banco; devem
ser reavaliados depois de novos dados ou mudanças de modelo. As métricas de
validação são estimativas, não uma garantia de erro futuro.

### Resultado dos treinamentos executados

Nos dados disponíveis na execução de 6 de dezembro de 2026, os modelos de
produção e custos usaram duas propriedades e geraram três previsões por
propriedade.

- **Produção:** Ridge foi selecionado nos três horizontes. O RMSE médio da
  validação foi aproximadamente 503 L, 527 L e 576 L para 1, 2 e 3 meses.
- **Custos:** Ridge foi selecionado para 1 mês; Random Forest para 2 e 3
  meses. O WAPE da validação foi aproximadamente 17,4%, 19,2% e 17,8%,
  respectivamente.
- **CEPEA:** Ridge foi selecionado para os três horizontes no treinamento
  executado. O comando de treinamento imprime as métricas atuais para cada
  horizonte.

Os resultados de produção e custos são baseados em apenas duas propriedades;
essa quantidade limita a avaliação da generalização para outras propriedades.

## Serialização e gravação no banco

Cada artefato `.joblib` contém os modelos selecionados por horizonte e os
metadados de treinamento e avaliação. Ao executar o treinamento, o processo:

1. aplica a migração do esquema;
2. consulta registros oficiais e prepara os dados;
3. grava o dataset tratado e o relatório EDA;
4. avalia os candidatos, ajusta os modelos finais e salva o artefato;
5. gera e grava os três meses seguintes no PostgreSQL.

Nas tabelas correspondentes, `previsao = 0` identifica dados oficiais e
`previsao = 1` identifica previsões. A chave de cada propriedade e período
permite apenas uma linha: uma previsão pode ser atualizada por um treinamento
posterior, mas não sobrescreve uma linha oficial. Quando um dado oficial chega
para um período previsto, ETL ou cadastro manual substitui a previsão e marca
a linha como oficial. O dashboard apresenta as séries oficiais e previstas
separadamente.

Para custos, a migração preenche `custo_total` nos registros oficiais usando a
soma das categorias, tratando `NULL` como zero. Os registros previstos
armazenam o total estimado em `custo_total` e mantêm as categorias nulas.

## Como executar

Configure o acesso ao PostgreSQL no arquivo `.env`. Execute os treinamentos no
terminal:

```powershell
python -m src.ml.train.cepea
python -m src.ml.train_production
python -m src.ml.train_costs
```