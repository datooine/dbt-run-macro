{% macro count_events(relation) %}
SELECT COUNT(*) AS n FROM {{ relation }}
{% endmacro %}

{% macro physical_relation(relation) %}
{% if relation is string %}{{ exceptions.raise_compiler_error('Expected a native Relation') }}{% endif %}
SELECT COUNT(*) AS n FROM {{ relation }}
{% endmacro %}

{% macro compare(left, right) %}
SELECT COUNT(*) AS n FROM {{ left }}
UNION ALL
SELECT COUNT(*) AS n FROM {{ right }}
{% endmacro %}

{% macro safe_ratio(a, b) %}SAFE_DIVIDE({{ a }}, {{ b }}){% endmacro %}

{% macro columns(names) %}{{ names | join(', ') }}{% endmacro %}

{% macro named(value='default', enabled=true) %}
SELECT {{ tojson(value) }} AS value, {{ 'TRUE' if enabled else 'FALSE' }} AS enabled
{% endmacro %}

{% macro no_args() %}SELECT 42 AS answer{% endmacro %}

{% macro json_values(data) %}{{ return(tojson(data)) }}{% endmacro %}

{% macro nested(data) %}
{{ return(tojson({'database': data[0]['relation'].database,
                 'schema': data[0]['relation'].schema,
                 'identifier': data[0]['relation'].identifier,
                 'cte': data[1]['relation'], 'values': data[2]})) }}
{% endmacro %}

{% macro dispatched(relation) %}
{{ return(adapter.dispatch('count_rows', 'fixture_macros')(relation)) }}
{% endmacro %}
{% macro default__count_rows(relation) %}SELECT 'default' AS flavor FROM {{ relation }}{% endmacro %}
{% macro bigquery__count_rows(relation) %}SELECT 'bigquery' AS flavor FROM {{ relation }}{% endmacro %}

{% macro noisy() %}
{{ log('fixture log', info=true) }}
{{ print('fixture print') }}
SELECT 1 AS n
{% endmacro %}

{% macro warehouse_query() %}
{% set result = run_query('SELECT 1') %}
SELECT 1
{% endmacro %}

{% macro warehouse_catalog(relation) %}
{% set columns = adapter.get_columns_in_relation(relation) %}
SELECT 1
{% endmacro %}

{% macro warehouse_via_helper(relation) %}
{{ return(fixture_macros.warehouse_catalog(relation)) }}
{% endmacro %}

{% macro warehouse_via_alias(relation) %}
{% set warehouse = adapter %}
{% set columns = warehouse.get_columns_in_relation(relation) %}
SELECT 1
{% endmacro %}

{% macro warehouse_via_dispatch(relation) %}
{{ return(adapter.dispatch('warehouse_columns', 'fixture_macros')(relation)) }}
{% endmacro %}
{% macro default__warehouse_columns(relation) %}SELECT 1{% endmacro %}
{% macro bigquery__warehouse_columns(relation) %}
{% set columns = adapter.get_columns_in_relation(relation) %}
SELECT 1
{% endmacro %}

{% test supplied(model) %}
SELECT 1 FROM {{ model }}
{% endtest %}

{% macro warehouse_via_parameter(relation) %}
{{ return(fixture_macros.catalog_from_parameter(adapter, relation)) }}
{% endmacro %}
{% macro catalog_from_parameter(a, relation) %}
{% set columns = a.get_columns_in_relation(relation) %}
SELECT 1
{% endmacro %}

{% macro get_relation() %}SELECT 42 AS supplied_relation{% endmacro %}

{% macro native_values(start=1, stop=4) %}
{{ return(range(start, stop) | list) }}
{% endmacro %}
{% macro native_record(value) %}
{{ return({'value': value, 'enabled': true}) }}
{% endmacro %}

{% macro caller_select(label) %}
SELECT '{{ label }}' AS label, {{ caller() | trim }} AS value
{% endmacro %}

{% macro configured_values() %}
{{ return(tojson({'flag': var('fixture_flag', false), 'value': var('fixture_value', 'package-default')})) }}
{% endmacro %}

{% macro optional_catalog(relation) %}
{% if var('fixture_check_catalog', false) and relation is not string %}
{% set columns = adapter.get_columns_in_relation(relation) %}
{% endif %}
SELECT COUNT(*) AS n FROM {{ relation }}
{% endmacro %}

{% macro optional_catalog_helper(relation) %}
{{ return(fixture_macros.optional_catalog(relation)) }}
{% endmacro %}

{% macro optional_catalog_dispatched(relation) %}
{{ return(adapter.dispatch('optional_catalog_impl', 'fixture_macros')(relation)) }}
{% endmacro %}
{% macro default__optional_catalog_impl(relation) %}
{{ return(fixture_macros.optional_catalog(relation)) }}
{% endmacro %}
{% macro bigquery__optional_catalog_impl(relation) %}
{{ return(fixture_macros.optional_catalog(relation)) }}
{% endmacro %}

{% macro adapter_probe(label) %}
{{ return(adapter.dispatch('adapter_probe_impl', 'fixture_macros')(label)) }}
{% endmacro %}
{% macro default__adapter_probe_impl(label) %}{{ return('default:' ~ label) }}{% endmacro %}
{% macro bigquery__adapter_probe_impl(label) %}{{ return('bigquery:' ~ label) }}{% endmacro %}
{% macro snowflake__adapter_probe_impl(label) %}{{ return('snowflake:' ~ label) }}{% endmacro %}
{% macro duckdb__adapter_probe_impl(label) %}{{ return('duckdb:' ~ label) }}{% endmacro %}
