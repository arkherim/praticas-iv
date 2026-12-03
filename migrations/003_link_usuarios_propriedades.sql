BEGIN;

CREATE TABLE IF NOT EXISTS usuario_propriedade (
    id_usuario UUID NOT NULL REFERENCES usuario (id_usuario) ON DELETE CASCADE,
    id_propriedade UUID NOT NULL REFERENCES propriedade (id_propriedade) ON DELETE CASCADE,
    vinculada_em TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (id_usuario, id_propriedade),
    UNIQUE (id_propriedade)
);

CREATE INDEX IF NOT EXISTS ix_usuario_propriedade_id_usuario
    ON usuario_propriedade (id_usuario);

COMMIT;
