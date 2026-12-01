{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if target.database | upper not in ['ITCS544_CMS_OLAP_LAB', 'ITCS544_CMS_DEV', 'ITCS544_CMS_TEST', 'ITCS544_DBT_FIXTURE']
        or target.schema | lower != 'dbt_itcs544' -%}
        {{ exceptions.raise_compiler_error('dbt outputs must stay in dbt_itcs544 on an isolated ITCS544 database.') }}
    {%- endif -%}
    {{ target.schema }}
{%- endmacro %}
