"""Generic database table plotting function. Should be written to work with ANY table provided."""

import decimal
import re
import time

from urllib.parse import parse_qs, urljoin, urlsplit

import numpy
import requests
from cachetools.func import ttl_cache
from cachetools import TTLCache, cached
from cachetools.keys import hashkey

import flask
import pandas
import psycopg

from . import generator, utils, app, config

########## Label queries ############
@ttl_cache(ttl = 86400) # cache for one day.
def preevents_label_query():
    with utils.PREEVENTSSQLCursor() as cursor:
        cursor.execute("""
WITH displayname_dataset_counts AS (
    SELECT
        display_names.displayname,
        disciplines.discipline_name,
        COUNT(DISTINCT datasets.dataset_id) AS dataset_count
    FROM disciplines
    INNER JOIN datasets ON datasets.discipline_id = disciplines.discipline_id
    INNER JOIN datastreams ON datastreams.dataset_id = datasets.dataset_id
    INNER JOIN variables ON variables.variable_id = datastreams.variable_id
    INNER JOIN displaynames AS display_names ON display_names.displayname_id = variables.displayname_id
    WHERE variables.unit_id != 6 --id 6 = categorical
    GROUP BY display_names.displayname, disciplines.discipline_name
)
SELECT DISTINCT ON (enhanced_displayname, discipline_name)
    CASE
        WHEN ddc.dataset_count > 1 THEN display_names.displayname || ' (' || datasets.dataset_name || ')'
        ELSE display_names.displayname
    END AS enhanced_displayname,
    disciplines.discipline_name,
    datasets.dataset_id,
    datastreams.variable_id,
    variable_name,
    variable_description,
    dataset_description
FROM disciplines
INNER JOIN datasets ON datasets.discipline_id = disciplines.discipline_id
INNER JOIN datastreams ON datastreams.dataset_id = datasets.dataset_id
INNER JOIN variables ON variables.variable_id = datastreams.variable_id
INNER JOIN displaynames AS display_names ON display_names.displayname_id = variables.displayname_id
INNER JOIN displayname_dataset_counts AS ddc ON ddc.displayname = display_names.displayname AND ddc.discipline_name = disciplines.discipline_name
WHERE variables.unit_id != 6 --id 6 = categorical
ORDER BY discipline_name, enhanced_displayname
"""
                    )
        return cursor.fetchall()

def get_preevents_labels():
    try:
        with utils.PostgreSQLCursor("multiplot") as cursor:
            cursor.execute("SELECT dataset_id,variable_id,hidden FROM preevents")
            display_flags = {
                (x[0], x[1]): x[2]
                for x in cursor
            }
    except Exception as e:
        app.logger.error(f"Error getting preevents display flags: {e}")
        display_flags = {}

    try:
        labels = [
            label[:2]
            for label in preevents_label_query()
            if not display_flags.get(label[2:4], False)
        ]
    except Exception as e:
        app.logger.error(f"Error getting preevents labels: {e}")
        labels = []
    return labels

######## Processing #################
def parse_condition(condition):
    """
    Parse condition like:
      - 'datavalue=0'
      - 'categoryvalue.satellite = Aqua'
      - 'categoryvalue->>satellite != Aqua'
    Returns: (is_jsonb, field/column name, optional key, operator, value)
    """
    condition = condition.strip()

    # Match JSON-style: categoryvalue.satellite or categoryvalue->>satellite
    json_match = re.match(
        r"^(\w+)(?:\.|->>)(\w+)\s*(=|!=|>=|<=|>|<)\s*(.+)$",
        condition
    )
    if json_match:
        column, key, operator, value = json_match.groups()
        is_jsonb = True
    else:
        # Standard field match
        match = re.match(r'^(\w+)\s*(=|!=|>=|<=|>|<)\s*(.+)$', condition)
        if not match:
            raise ValueError(f"Invalid condition format: {condition}")
        column, operator, value = match.groups()
        key = None
        is_jsonb = False

    # Sanitize operator
    if operator not in ('=', '!=', '>=', '<=', '>', '<'):
        raise ValueError(f"Unsupported operator: {operator}")

    # Try to cast value to int or float
    value = value.strip()
    if value.lstrip('-').isdigit():
        value = int(value)
    elif re.match(r'^-?\d+\.\d+$', value):
        value = float(value)
    # Otherwise treat as string (safe as parameter)

    return is_jsonb, column, key, operator, value

@app.route('/preeventsMeta')
def preevents_metadata_web():
    volcano = flask.request.args['volcano']
    tag = flask.request.args['tag']
    category, title = tag.split("|")
    meta_args = [category, title, utils.VOLC_IDS[volcano]]

    metadata = get_preevents_metadata(meta_args)

    return flask.jsonify(metadata)


PREEVENTS_BASE_URL = 'https://preeventsdb.gi.alaska.edu/'


@app.route('/preeventsUpload/<int:upload_id>')
def get_preevents_upload(upload_id):
    """Fetch upload metadata from PREEVENTS by ID and proxy the image bytes."""
    if upload_id < 0:
        return "Invalid upload ID", 400

    api_key = getattr(config, 'PREEVENTS_KEY', None)
    if not api_key:
        app.logger.error("PREEVENTS_KEY is not configured")
        return "PREEVENTS upload service is not configured", 500

    api_url = f"{PREEVENTS_BASE_URL}api/v1/uploads/{upload_id}"
    try:
        response = requests.get(
            api_url,
            headers={'X-API-Key': api_key},
            timeout=10,
            verify=True,
        )
    except requests.exceptions.Timeout:
        return "PREEVENTS service timed out", 504
    except requests.exceptions.RequestException:
        return "Unable to contact PREEVENTS service", 502

    if response.status_code == 404:
        return "Upload not found", 404
    if not response.ok:
        return "PREEVENTS service returned an error", 502

    try:
        metadata = response.json()
    except ValueError:
        return "PREEVENTS service returned invalid upload metadata", 502

    web_path = metadata.get('web_path')
    if not web_path:
        return "PREEVENTS service returned invalid upload metadata", 502

    target_url = urljoin(PREEVENTS_BASE_URL, web_path)
    if urlsplit(target_url)[:2] != urlsplit(PREEVENTS_BASE_URL)[:2]:  # (scheme, netloc)
        return "PREEVENTS service returned invalid upload metadata", 502

    try:
        img_response = requests.get(
            target_url,
            stream=True,
            timeout=15,
            verify=True,
        )
    except requests.exceptions.Timeout:
        return "Image server timed out", 504
    except requests.exceptions.RequestException:
        return "Unable to fetch image from PREEVENTS", 502

    if img_response.status_code == 404:
        img_response.close()
        return "Image file not found", 404
    if not img_response.ok:
        img_response.close()
        return "Image server returned an error", 502

    def generate():
        try:
            for chunk in img_response.iter_content(chunk_size=65536):
                if chunk:
                    yield chunk
        finally:
            img_response.close()

    headers = {
        'Cache-Control': 'private, max-age=86400',
        'X-Preevents-Upload-Id': str(upload_id),
        'Access-Control-Expose-Headers': 'X-Preevents-Upload-Id',
    }
    content_length = img_response.headers.get('Content-Length')
    if content_length:
        headers['Content-Length'] = content_length

    return flask.Response(
        flask.stream_with_context(generate()),
        status=200,
        content_type=img_response.headers.get('Content-Type', 'application/octet-stream'),
        headers=headers,
    )


@app.route('/hotlinkImage')
def hotlink_image():
    """Look up the HotLINK VIIRS image upload ID for a single point and proxy the image."""
    volcano = flask.request.args.get('volcano')
    timestamp = flask.request.args.get('timestamp')
    device = flask.request.args.get('device')
    sub_feature = flask.request.args.get('subFeature')

    if not timestamp or (not volcano and not sub_feature):
        return "Missing required volcano or timestamp parameter", 400

    if sub_feature and sub_feature != '__NONE__':
        volc_id = sub_feature
    else:
        volc_id = utils.VOLC_IDS.get(volcano)
        if volc_id is None:
            return f"Unknown volcano: {volcano}", 400

    sql = """
        SELECT dv.datavalue
        FROM datavalues dv
        INNER JOIN datastreams ds ON ds.datastream_id = dv.datastream_id
        INNER JOIN variables v ON v.variable_id = ds.variable_id
        INNER JOIN devices d ON d.device_id = ds.device_id
        WHERE ds.volcano_id = %s
          AND v.variable_name = 'VIIRS image'
          AND dv.timestamp = %s
          AND dv.datavalue IS NOT NULL
          AND dv.datavalue::text != 'NaN'
    """
    params = [volc_id, timestamp]

    if device:
        sql += " AND d.device_name = %s"
        params.append(device)

    sql += " LIMIT 1"

    try:
        with utils.PREEVENTSSQLCursor() as cursor:
            cursor.execute(sql, params)
            row = cursor.fetchone()
    except Exception as e:
        app.logger.error(f"Error looking up HotLINK image ID: {e}")
        return "Error querying PREEVENTS database", 502

    if row is None or row[0] is None:
        return "No image available for this observation", 404

    try:
        upload_id = int(row[0])
    except (TypeError, ValueError):
        app.logger.error(f"Invalid upload ID returned for HotLINK image: {row[0]}")
        return "Invalid image upload ID in database", 502

    return get_preevents_upload(upload_id)

def meta_key(meta_args, cursor = None, requested_types = ()):
    if requested_types is None:
        requested_types = ()    
    return hashkey(*meta_args, tuple(requested_types))

##### DEBUG: REMOVE COMMENT #####
#@cached(cache = TTLCache(maxsize = 128, ttl = 86400), key = meta_key)
def get_preevents_metadata(meta_args, cursor = None, requested_types = None ):
    if cursor is None:
        with utils.PREEVENTSSQLCursor() as cursor:
            return _fetch_preevents_metadata(meta_args, cursor, requested_types)
    else:
        return _fetch_preevents_metadata(meta_args, cursor, requested_types)

def _fetch_preevents_metadata(meta_args, cursor, requested_types):
    METADATA_SQL = """SELECT
        array_agg(datastream_id),
        array_agg(device_name),
        array_agg(unit_name),
        array_agg(distinct(datasets.observation_table)),
--        ARRAY['datavalues']::text[],
        datastreams.dataset_id,
        datastreams.variable_id
    FROM datastreams
    INNER JOIN datasets ON datastreams.dataset_id=datasets.dataset_id
    INNER JOIN disciplines ON disciplines.discipline_id=datasets.discipline_id
    LEFT JOIN devices ON devices.device_id=datastreams.device_id
    INNER JOIN variables ON variables.variable_id=datastreams.variable_id
    INNER JOIN displaynames ON variables.displayname_id=displaynames.displayname_id
    INNER JOIN units ON variables.unit_id=units.unit_id
    WHERE discipline_name=%s
        AND displayname=%s
        AND volcano_id=%s
    """

    if requested_types is not None:
        METADATA_SQL += " AND device_name=ANY(%s)"
        meta_args.append(requested_types)

    METADATA_SQL += """
    GROUP BY datastreams.dataset_id, datastreams.variable_id
    ORDER BY datastreams.dataset_id"""

    cursor.execute(METADATA_SQL, meta_args)
    return cursor.fetchone()


@generator(get_preevents_labels)
def plot_preevents_dataset(volcano, start=None, end=None):
    """Get plot data for a specified dataset from the database"""

    volc_id = utils.VOLC_IDS[volcano]
    tag = utils.current_plot_tag.get()

    category, title = tag.split("|")
    query_string = flask.request.args.get('addArgs', '')
    query_args = parse_qs(query_string)
    requested_types = query_args.get('types')
    requested_filters = query_args.get('filters', [])
    requested_subFeature = query_args.get('subFeature', ['__NONE__'])[0]
    if requested_subFeature != "__NONE__":
        volc_id = requested_subFeature

    args = {
        'volcano_id': volc_id,
    }

    data_withs = []
    data_wheres = [
        psycopg.sql.SQL("dv.datastream_id = ANY(%(datastream_ids)s)"),
        psycopg.sql.SQL("dv.datavalue IS NOT NULL"),
        psycopg.sql.SQL("dv.datavalue::text!='NaN'")
    ]

    if start is not None:
        data_wheres.append(psycopg.sql.SQL("dv.timestamp>=%(start_time)s"))
        # start -= timedelta(days = 366)
        args['start_time'] = start
    if end is not None:
        # end += timedelta(days = 366)
        data_wheres.append(psycopg.sql.SQL("dv.timestamp<=%(end_time)s"))
        args['end_time'] = end

    for i, filter_value in enumerate(requested_filters):
        try:
            filter_var_id, condition = filter_value.split('|')
            filter_var_id = int(filter_var_id)

            # Parse the condition
            is_json, field, key, operator, value = parse_condition(condition)
        except ValueError:
            app.logger.error(f"Bad filter passed. Not using. {filter_value}")
            continue

        # Alias values
        filter_alias = psycopg.sql.Identifier(f"filter_{i}")
        datavalue_alias = psycopg.sql.Identifier(f"dv{i}")
        var_param = f"variable_id_{i}"
        value_param = f"value_{i}"

        filter_sql = psycopg.sql.SQL("""
        {filter_alias} AS (
            SELECT datastream_id, device_id, dataset_id, volcano_id
            FROM datastreams
            WHERE variable_id={var_id}
            AND volcano_id=%(volcano_id)s
        )
        """).format(
               filter_alias=filter_alias,
               var_id=psycopg.sql.Placeholder(var_param),
        )
        data_withs.append(filter_sql)
        args[var_param] = filter_var_id

        if is_json:
            # Safely construct: column->>'key'
            field_expr = psycopg.sql.SQL("{}->>{}").format(
                psycopg.sql.Identifier(field),
                psycopg.sql.Literal(key)
            )
        else:
            field_expr = psycopg.sql.Identifier(field)

        join_sql = psycopg.sql.SQL("""
        EXISTS (SELECT 1
            FROM {f_alias} f{idx}
            JOIN datavalues {dv_alias}
              ON {dv_alias}.datastream_id = f{idx}.datastream_id
              AND {dv_alias}.timestamp = dv.timestamp
              AND {dv_alias}.{field} {op} {threshold}
            WHERE f{idx}.device_id = d.device_id
            AND f{idx}.dataset_id = ds.dataset_id
            AND {dv_alias}.timestamp>=%(start_time)s
            AND {dv_alias}.timestamp<=%(end_time)s
        )
        """).format(
            f_alias=filter_alias,
            dv_alias=datavalue_alias,
            idx=psycopg.sql.SQL(str(i)),
            field=field_expr,
            op=psycopg.sql.SQL(operator),
            threshold=psycopg.sql.Placeholder(value_param)
        )
        data_wheres.append(join_sql)
        args[value_param] = value


    wheres_sql = (
        psycopg.sql.SQL("WHERE ") + psycopg.sql.SQL('\nAND ').join(data_wheres)
        if data_wheres
        else psycopg.sql.SQL("")
    )

    with_sql = (
        psycopg.sql.SQL("WITH ") + psycopg.sql.SQL(',\n').join(data_withs)
        if data_withs
        else psycopg.sql.SQL("")
    )

    data_sql = psycopg.sql.SQL("""
    {withs}
    SELECT dv.timestamp, dv.datavalue, d.device_name
    FROM {table} dv
    INNER JOIN datastreams ds ON ds.datastream_id=dv.datastream_id
    LEFT JOIN devices d ON d.device_id=ds.device_id
    {wheres}
    ORDER BY d.device_name, dv.timestamp
    """)

    meta_args = [category, title, volc_id]

    with utils.PREEVENTSSQLCursor() as cursor:
        metadata = get_preevents_metadata(meta_args, cursor, requested_types)

        if metadata is None:
            raise FileNotFoundError(f"Unable to locate metadata for {category} - {title}")

        datastreams, types, units, tables, dataset_id, variable_id = metadata
        units = [u if u != 'unitless' else '' for u in units]
        if all(x == units[0] for x in units):
            units = units[0]
        else:
            units = dict(zip(types, units))

        if len(set(tables)) != 1:
            # If this is something we want to deal with, we can re-structure the data_sql
            # to do a UNION_ALL of selects (the section after the withs but before the ORDER BY)
            # built off of all the tables.
            raise ValueError("Multiple data tables found!")
        else:
            table = tables[0]

        args['datastream_ids'] = datastreams

        # Compose the data request SQL statement
        t1 = time.time()
        data_sql = data_sql.format(
            withs=with_sql,
            wheres=wheres_sql,
            table = psycopg.sql.Identifier(table)
        )
        cursor.execute(data_sql, args)
        app.logger.warning(f"Ran preevents query in {time.time() - t1}")
        df = pandas.DataFrame(cursor, columns=['datetime', 'value', 'type'])

    if len(df) == 0:
        raise FileNotFoundError("Unable to find requested data")

    # Get rid of any NaN values. There shouldn't be any at this point, but better safe (belt-and-suspenders)
    df = df.dropna(subset = ['value'])

    df['datetime'] = df['datetime'].apply(lambda x: pandas.to_datetime(x).isoformat())
    # look for any overrides for this plot
    with utils.PostgreSQLCursor("multiplot") as cursor:
        cursor.execute("SELECT overrides FROM preevents WHERE dataset_id=%s and variable_id=%s",
                       (dataset_id, variable_id))
        overrides = cursor.fetchone()
        if overrides is not None:
            overrides = overrides[0]

    # Set a log Y Axis for the specified plot types if value exceeds threshold
    log_types = {'HotLINK Radiative Power'}
    if title in log_types and want_log(df['value']):
        #  Ensure the overrides dictionary exists
        overrides = overrides or {}

        # Set a default for the layout key to make sure *it* exists
        overrides.setdefault('layout', {})
        overrides['layout'].setdefault('yaxis', {})
        overrides['layout']['yaxis']['type'] = 'log'

    result ={
        'types': types,
        'labels': units,
        'plotOverrides': overrides,
    }

    # convert Decimal values to *real* numbers
    if len(df) > 0 and isinstance(df['value'].iloc[0], decimal.Decimal):
        df['value'] = df['value'].astype(float)

    valid_types = [t for t in types if t is not None] if types else []

    if valid_types:
        df['type'] = df['type'].fillna('None')
        type_df = df.groupby("type")
        for record_type in types:
            lookup_type = 'None' if record_type is None else record_type
            try:
                result[lookup_type] = type_df.get_group(lookup_type).to_dict(orient='list')
            except KeyError:
                if type(units) == dict and record_type in units:
                    del units[record_type]
    else:
        result[title] = df.to_dict(orient='list')


    return result

def want_log(data_array, min_orders_of_magnitude = 3):
    # 1. Filter out non-positive values (0 or less)
        # Log scales require positive values.
        positive_data = data_array[data_array > 0]

        # 2. Handle edge case: All data is zero or the array is empty
        if positive_data.size < 2:
            return False

        data_min = positive_data.min()
        data_max = positive_data.max()

        # 3. Calculate the Ratio (Max / Min)
        if data_min == 0:
            # Should not happen due to step 1, but as a safeguard:
            return False

        # Calculate the orders of magnitude (log10 of the ratio)
        dynamic_range_log = numpy.log10(data_max / data_min)

        # 4. Apply the Threshold
        # If the range spans more than, say, 3.5 orders of magnitude (about 3162x),
        # a linear plot will heavily compress the small values.
        return dynamic_range_log >= min_orders_of_magnitude
