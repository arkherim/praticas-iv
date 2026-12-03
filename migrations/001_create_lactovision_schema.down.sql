-- Rollback da migration 001. Remove os dados dessas tabelas.
BEGIN;
DROP TABLE IF EXISTS usuario_propriedade;
DROP TABLE IF EXISTS preco_cepea_mensal;
DROP TABLE IF EXISTS custo;
DROP TABLE IF EXISTS preco;
DROP TABLE IF EXISTS producao;
DROP TABLE IF EXISTS propriedade;
DROP TABLE IF EXISTS usuario;
COMMIT;
