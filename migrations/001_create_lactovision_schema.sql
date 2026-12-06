-- Esquema completo do LactoVisão. Pode ser reexecutado para completar tabelas existentes.

BEGIN;

CREATE TABLE IF NOT EXISTS propriedade (
    id_propriedade UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    endereco       TEXT NOT NULL,
    cidade         TEXT NOT NULL,
    estado         VARCHAR(100) NOT NULL,
    qtd_vacas      INTEGER NOT NULL CHECK (qtd_vacas >= 0)
);

CREATE TABLE IF NOT EXISTS usuario (
    id_usuario UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    nome VARCHAR(120) NOT NULL,
    email VARCHAR(320) NOT NULL UNIQUE,
    senha_hash TEXT NOT NULL,
    criado_em TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS usuario_propriedade (
    id_usuario UUID NOT NULL REFERENCES usuario (id_usuario) ON DELETE CASCADE,
    id_propriedade UUID NOT NULL REFERENCES propriedade (id_propriedade) ON DELETE CASCADE,
    vinculada_em TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (id_usuario, id_propriedade)
);

ALTER TABLE usuario_propriedade
    DROP CONSTRAINT IF EXISTS usuario_propriedade_id_propriedade_key;

CREATE INDEX IF NOT EXISTS ix_usuario_propriedade_id_usuario
    ON usuario_propriedade (id_usuario);
CREATE INDEX IF NOT EXISTS ix_usuario_propriedade_id_propriedade
    ON usuario_propriedade (id_propriedade);

CREATE TABLE IF NOT EXISTS producao (
    id_producao      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ano              SMALLINT NOT NULL,
    mes              SMALLINT NOT NULL,
    volume_litros    NUMERIC(14, 2) NOT NULL CHECK (volume_litros >= 0),
    n_vacas_lactacao INTEGER NOT NULL CHECK (n_vacas_lactacao >= 0),
    tipo_alimentacao TEXT,
    id_propriedade   UUID NOT NULL REFERENCES propriedade (id_propriedade),
    previsao         SMALLINT NOT NULL DEFAULT 0
);

ALTER TABLE producao
    ADD COLUMN IF NOT EXISTS ano SMALLINT;
ALTER TABLE producao
    ADD COLUMN IF NOT EXISTS mes SMALLINT;
ALTER TABLE producao
    ADD COLUMN IF NOT EXISTS previsao SMALLINT DEFAULT 0;
UPDATE producao
    SET previsao = 0
    WHERE previsao IS NULL;
ALTER TABLE producao
    ALTER COLUMN previsao SET DEFAULT 0,
    ALTER COLUMN previsao SET NOT NULL;
ALTER TABLE producao
    DROP CONSTRAINT IF EXISTS ck_producao_previsao;
ALTER TABLE producao
    ADD CONSTRAINT ck_producao_previsao CHECK (previsao IN (0, 1));
ALTER TABLE producao
    ALTER COLUMN tipo_alimentacao DROP NOT NULL;

CREATE TABLE IF NOT EXISTS preco (
    id_preco_mes            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ano                     SMALLINT NOT NULL,
    mes                     SMALLINT NOT NULL,
    preco_litro_propriedade NUMERIC(10, 3) NOT NULL CHECK (preco_litro_propriedade >= 0),
    preco_cepea_estado      NUMERIC(10, 3) CHECK (preco_cepea_estado >= 0),
    preco_cepea_brasil      NUMERIC(10, 3) CHECK (preco_cepea_brasil >= 0),
    valor_total_pago        NUMERIC(14, 2) CHECK (valor_total_pago >= 0),
    id_propriedade          UUID NOT NULL REFERENCES propriedade (id_propriedade)
);

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'preco'
          AND column_name = 'preco_litro_sc'
    ) AND NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'preco'
          AND column_name = 'preco_cepea_estado'
    ) THEN
        ALTER TABLE preco
            RENAME COLUMN preco_litro_sc TO preco_cepea_estado;
    END IF;
END;
$$;

ALTER TABLE preco
    ADD COLUMN IF NOT EXISTS ano SMALLINT;
ALTER TABLE preco
    ADD COLUMN IF NOT EXISTS mes SMALLINT;
ALTER TABLE preco
    ADD COLUMN IF NOT EXISTS preco_cepea_estado NUMERIC(10, 3)
        CHECK (preco_cepea_estado >= 0);
ALTER TABLE preco
    ADD COLUMN IF NOT EXISTS preco_cepea_brasil NUMERIC(10, 3)
        CHECK (preco_cepea_brasil >= 0);
ALTER TABLE preco
    ADD COLUMN IF NOT EXISTS valor_total_pago NUMERIC(14, 2)
        CHECK (valor_total_pago >= 0);

CREATE TABLE IF NOT EXISTS custo (
    id_custo             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ano                  SMALLINT NOT NULL,
    mes                  SMALLINT NOT NULL,
    custo_racao          NUMERIC(14, 2) CHECK (custo_racao >= 0),
    custo_veterinario    NUMERIC(14, 2) CHECK (custo_veterinario >= 0),
    custo_outros_insumos NUMERIC(14, 2) CHECK (custo_outros_insumos >= 0),
    custo_energia        NUMERIC(14, 2) CHECK (custo_energia >= 0),
    custo_mao_de_obra    NUMERIC(14, 2) CHECK (custo_mao_de_obra >= 0),
    id_propriedade       UUID NOT NULL REFERENCES propriedade (id_propriedade),
    custo_total          NUMERIC(14, 2) NOT NULL DEFAULT 0,
    previsao             SMALLINT NOT NULL DEFAULT 0
);

ALTER TABLE custo
    ADD COLUMN IF NOT EXISTS ano SMALLINT;
ALTER TABLE custo
    ADD COLUMN IF NOT EXISTS mes SMALLINT;
ALTER TABLE custo
    ADD COLUMN IF NOT EXISTS custo_total NUMERIC(14, 2) DEFAULT 0;
ALTER TABLE custo
    ADD COLUMN IF NOT EXISTS previsao SMALLINT DEFAULT 0;
UPDATE custo
    SET previsao = 0
    WHERE previsao IS NULL;
UPDATE custo
    SET custo_total =
        COALESCE(custo_racao, 0) +
        COALESCE(custo_veterinario, 0) +
        COALESCE(custo_outros_insumos, 0) +
        COALESCE(custo_energia, 0) +
        COALESCE(custo_mao_de_obra, 0)
    WHERE previsao = 0;
ALTER TABLE custo
    ALTER COLUMN custo_total SET DEFAULT 0,
    ALTER COLUMN custo_total SET NOT NULL,
    ALTER COLUMN previsao SET DEFAULT 0,
    ALTER COLUMN previsao SET NOT NULL;
ALTER TABLE custo
    DROP CONSTRAINT IF EXISTS ck_custo_total;
ALTER TABLE custo
    ADD CONSTRAINT ck_custo_total CHECK (custo_total >= 0);
ALTER TABLE custo
    DROP CONSTRAINT IF EXISTS ck_custo_previsao;
ALTER TABLE custo
    ADD CONSTRAINT ck_custo_previsao CHECK (previsao IN (0, 1));

DO $$
DECLARE
    table_name TEXT;
    table_oid REGCLASS;
    legacy_attnum SMALLINT;
    constraint_name TEXT;
    index_oid REGCLASS;
BEGIN
    FOREACH table_name IN ARRAY ARRAY['producao', 'preco', 'custo']
    LOOP
        table_oid := to_regclass(format('%I.%I', current_schema(), table_name));
        SELECT attnum
        INTO legacy_attnum
        FROM pg_attribute
        WHERE attrelid = table_oid
          AND attname = 'mes_ano'
          AND NOT attisdropped;

        IF legacy_attnum IS NOT NULL THEN
            EXECUTE format(
                'UPDATE %I SET ano = COALESCE(ano, EXTRACT(YEAR FROM mes_ano)::smallint), ' ||
                'mes = COALESCE(mes, EXTRACT(MONTH FROM mes_ano)::smallint)',
                table_name
            );

            FOR constraint_name IN
                SELECT conname
                FROM pg_constraint
                WHERE conrelid = table_oid
                  AND legacy_attnum = ANY (conkey)
                  AND contype <> 'n'
            LOOP
                EXECUTE format(
                    'ALTER TABLE %I DROP CONSTRAINT %I',
                    table_name,
                    constraint_name
                );
            END LOOP;

            FOR index_oid IN
                SELECT indexrelid::regclass
                FROM pg_index
                WHERE indrelid = table_oid
                  AND legacy_attnum = ANY (indkey)
            LOOP
                EXECUTE format('DROP INDEX %s', index_oid);
            END LOOP;

            EXECUTE format('ALTER TABLE %I DROP COLUMN mes_ano', table_name);
        END IF;
    END LOOP;
END;
$$;

ALTER TABLE producao
    ALTER COLUMN ano SET NOT NULL,
    ALTER COLUMN mes SET NOT NULL;
ALTER TABLE preco
    ALTER COLUMN ano SET NOT NULL,
    ALTER COLUMN mes SET NOT NULL;
ALTER TABLE custo
    ALTER COLUMN ano SET NOT NULL,
    ALTER COLUMN mes SET NOT NULL;

ALTER TABLE producao DROP CONSTRAINT IF EXISTS ck_producao_ano;
ALTER TABLE producao ADD CONSTRAINT ck_producao_ano CHECK (ano BETWEEN 1 AND 9999);
ALTER TABLE producao DROP CONSTRAINT IF EXISTS ck_producao_mes;
ALTER TABLE producao ADD CONSTRAINT ck_producao_mes CHECK (mes BETWEEN 1 AND 12);
ALTER TABLE preco DROP CONSTRAINT IF EXISTS ck_preco_ano;
ALTER TABLE preco ADD CONSTRAINT ck_preco_ano CHECK (ano BETWEEN 1 AND 9999);
ALTER TABLE preco DROP CONSTRAINT IF EXISTS ck_preco_mes;
ALTER TABLE preco ADD CONSTRAINT ck_preco_mes CHECK (mes BETWEEN 1 AND 12);
ALTER TABLE custo DROP CONSTRAINT IF EXISTS ck_custo_ano;
ALTER TABLE custo ADD CONSTRAINT ck_custo_ano CHECK (ano BETWEEN 1 AND 9999);
ALTER TABLE custo DROP CONSTRAINT IF EXISTS ck_custo_mes;
ALTER TABLE custo ADD CONSTRAINT ck_custo_mes CHECK (mes BETWEEN 1 AND 12);

CREATE TABLE IF NOT EXISTS preco_cepea_mensal (
    ano           SMALLINT NOT NULL,
    mes           SMALLINT NOT NULL,
    estado        VARCHAR(10) NOT NULL,
    preco_medio   DOUBLE PRECISION NOT NULL,
    previsao      SMALLINT NOT NULL DEFAULT 0,
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (ano, mes, estado)
);

ALTER TABLE preco_cepea_mensal
    ADD COLUMN IF NOT EXISTS previsao SMALLINT DEFAULT 0;
ALTER TABLE preco_cepea_mensal
    DROP CONSTRAINT IF EXISTS ck_preco_cepea_mensal_previsao;
UPDATE preco_cepea_mensal
    SET previsao = 0
    WHERE previsao IS NULL;
ALTER TABLE preco_cepea_mensal
    ALTER COLUMN previsao DROP DEFAULT;
ALTER TABLE preco_cepea_mensal
    ALTER COLUMN previsao TYPE SMALLINT
        USING CASE WHEN previsao IN (0, 1) THEN previsao::smallint ELSE NULL END;
ALTER TABLE preco_cepea_mensal
    ALTER COLUMN previsao SET DEFAULT 0,
    ALTER COLUMN previsao SET NOT NULL;
ALTER TABLE preco_cepea_mensal
    ADD CONSTRAINT ck_preco_cepea_mensal_previsao CHECK (previsao IN (0, 1));
ALTER TABLE preco_cepea_mensal
    ADD COLUMN IF NOT EXISTS ano SMALLINT;
ALTER TABLE preco_cepea_mensal
    ADD COLUMN IF NOT EXISTS mes SMALLINT;

DO $$
DECLARE
    table_oid REGCLASS := to_regclass(
        format('%I.%I', current_schema(), 'preco_cepea_mensal')
    );
    legacy_attnum SMALLINT;
    constraint_name TEXT;
    index_oid REGCLASS;
BEGIN
    SELECT attnum
    INTO legacy_attnum
    FROM pg_attribute
    WHERE attrelid = table_oid
      AND attname = 'data'
      AND NOT attisdropped;

    IF legacy_attnum IS NOT NULL THEN
        EXECUTE
            'UPDATE preco_cepea_mensal ' ||
            'SET ano = COALESCE(ano, EXTRACT(YEAR FROM data)::smallint), ' ||
            'mes = COALESCE(mes, EXTRACT(MONTH FROM data)::smallint)';

        FOR constraint_name IN
            SELECT conname
            FROM pg_constraint
            WHERE conrelid = table_oid
              AND legacy_attnum = ANY (conkey)
              AND contype <> 'n'
        LOOP
            EXECUTE format(
                'ALTER TABLE preco_cepea_mensal DROP CONSTRAINT %I',
                constraint_name
            );
        END LOOP;

        FOR index_oid IN
            SELECT indexrelid::regclass
            FROM pg_index
            WHERE indrelid = table_oid
              AND legacy_attnum = ANY (indkey)
        LOOP
            EXECUTE format('DROP INDEX %s', index_oid);
        END LOOP;

        ALTER TABLE preco_cepea_mensal DROP COLUMN data;
    END IF;
END;
$$;

ALTER TABLE preco_cepea_mensal
    ALTER COLUMN ano SET NOT NULL,
    ALTER COLUMN mes SET NOT NULL;
ALTER TABLE preco_cepea_mensal
    DROP CONSTRAINT IF EXISTS ck_preco_cepea_mensal_ano;
ALTER TABLE preco_cepea_mensal
    ADD CONSTRAINT ck_preco_cepea_mensal_ano CHECK (ano BETWEEN 1 AND 9999);
ALTER TABLE preco_cepea_mensal
    DROP CONSTRAINT IF EXISTS ck_preco_cepea_mensal_mes;
ALTER TABLE preco_cepea_mensal
    ADD CONSTRAINT ck_preco_cepea_mensal_mes CHECK (mes BETWEEN 1 AND 12);
ALTER TABLE preco_cepea_mensal
    DROP CONSTRAINT IF EXISTS preco_cepea_mensal_estado_check;
ALTER TABLE preco_cepea_mensal
    DROP CONSTRAINT IF EXISTS ck_preco_cepea_mensal_estado;
ALTER TABLE preco_cepea_mensal
    ADD CONSTRAINT ck_preco_cepea_mensal_estado
    CHECK (estado = 'brasil' OR estado ~ '^[a-z]{2}$');

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = to_regclass(
            format('%I.%I', current_schema(), 'preco_cepea_mensal')
        )
          AND contype = 'p'
    ) THEN
        ALTER TABLE preco_cepea_mensal
            ADD CONSTRAINT preco_cepea_mensal_pkey PRIMARY KEY (ano, mes, estado);
    END IF;
END;
$$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_producao_propriedade_ano_mes
    ON producao (id_propriedade, ano, mes);
CREATE UNIQUE INDEX IF NOT EXISTS uq_preco_propriedade_ano_mes
    ON preco (id_propriedade, ano, mes);
CREATE UNIQUE INDEX IF NOT EXISTS uq_custo_propriedade_ano_mes
    ON custo (id_propriedade, ano, mes);
CREATE INDEX IF NOT EXISTS ix_producao_id_propriedade
    ON producao (id_propriedade);
CREATE INDEX IF NOT EXISTS ix_preco_id_propriedade
    ON preco (id_propriedade);
CREATE INDEX IF NOT EXISTS ix_custo_id_propriedade
    ON custo (id_propriedade);

COMMIT;
