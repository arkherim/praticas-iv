# Diagrama ER do LactoVisão (Atualizado)

```mermaid
erDiagram
    PROPRIEDADE ||--o{ PRODUCAO : registra
    PROPRIEDADE ||--o{ PRECO : recebe
    PROPRIEDADE ||--o{ CUSTO : registra

    PROPRIEDADE {
        UUID id_propriedade PK
        TEXT endereco
        TEXT cidade
        VARCHAR estado
        INTEGER qtd_vacas
    }

    PRODUCAO {
        UUID id_producao PK
        SMALLINT ano
        SMALLINT mes
        NUMERIC_14_2 volume_litros
        INTEGER n_vacas_lactacao
        TEXT tipo_alimentacao
        UUID id_propriedade FK
    }

    PRECO {
        UUID id_preco_mes PK
        SMALLINT ano
        SMALLINT mes
        NUMERIC_10_3 preco_litro_propriedade
        NUMERIC_10_3 preco_cepea_estado
        NUMERIC_10_3 preco_cepea_brasil
        NUMERIC_14_2 valor_total_pago
        UUID id_propriedade FK
    }

    CUSTO {
        UUID id_custo PK
        SMALLINT ano
        SMALLINT mes
        NUMERIC_14_2 custo_racao
        NUMERIC_14_2 custo_veterinario
        NUMERIC_14_2 custo_outros_insumos
        NUMERIC_14_2 custo_energia
        NUMERIC_14_2 custo_mao_de_obra
        UUID id_propriedade FK
    }

    PRECO_CEPEA_MENSAL {
        SMALLINT ano PK
        SMALLINT mes PK
        VARCHAR estado PK
        DOUBLE_PRECISION preco_medio
        TIMESTAMPTZ atualizado_em
    }
```