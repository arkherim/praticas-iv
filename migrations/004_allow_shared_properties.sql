BEGIN;

ALTER TABLE usuario_propriedade
    DROP CONSTRAINT IF EXISTS usuario_propriedade_id_propriedade_key;

CREATE INDEX IF NOT EXISTS ix_usuario_propriedade_id_propriedade
    ON usuario_propriedade (id_propriedade);

COMMIT;
