"""Limit the SQL agent to a single query. The database role must also be read-only."""

import re

from langchain_community.utilities import SQLDatabase
from sqlalchemy.exc import SQLAlchemyError
from sqlglot import Dialect, exp
from sqlglot.dialects.oracle import Oracle
from sqlglot.errors import SqlglotError
from sqlglot.tokens import TokenType


class _DM8(Oracle):
    """DM8 supports TOP in addition to Oracle-style row limiting."""

    class Tokenizer(Oracle.Tokenizer):
        KEYWORDS = {**Oracle.Tokenizer.KEYWORDS, "TOP": TokenType.TOP}


# GaussDB uses PostgreSQL syntax.
# DB2 uses the common SQL grammar. Never transpile the SQL sent to the driver.
_DIALECTS = {
    "mysql": "mysql",
    "postgresql": "postgres",
    "opengauss": "postgres",
    "gaussdb": "postgres",
    "oracle": "oracle",
    "dm": _DM8,
    "dm8": _DM8,
    "db2": "",
    "ibm_db_sa": "",
    "sqlite": "sqlite",
}

# Allow query structure and known pure expressions at EVERY depth, including
# CTEs and subqueries. New parser nodes must be reviewed before allowing them.
_READ_NODES = frozenset(
    """
    select subquery union intersect except with cte from table tablealias join
    column identifier alias literal star null boolean distinct where group having
    order ordered limit limitoptions offset fetch window windowspec partition
    qualify filter withingroup groupingsets cube rollup lateral values tuple paren
    and or not eq neq gt gte lt lte nullsafeeq nullsafeneq is in exists between
    like ilike escape regexplike regexpilike any all
    add sub mul div intdiv mod neg dpipe bitwiseand bitwiseor bitwisexor
    bitwiseleftshift bitwiserightshift bitwisenot case if coalesce nullif decodecase
    cast trycast datatype datatypeparam var interval attimezone
    count countif sum avg min max stddev stddevpop stddevsamp variance variancepop
    median percentilecont percentiledisc groupconcat arrayagg booland boolor
    rownumber rank denserank percentrank ntile lag lead firstvalue lastvalue nthvalue
    abs ceil floor round trunc pow sqrt log ln exp sign greatest least
    lower upper length bytelength trim substring left right concat concatws
    replace regexpreplace regexpextract splitpart strposition reverse pad initcap
    tonumber nvl2 date time timestamp currentdate currenttime currenttimestamp localtimestamp
    year quarter month week day dayofmonth dayofweek dayofyear hour minute second
    extract dateadd datesub datediff datetrunc addmonths lastday timestampdiff
    timestampadd timestampsub timestamptrunc timetostr strtodate strtotime tochar
    tsordstodate tsordstotimestamp tsordstotime unixtotime timetounix
    jsonextract jsonextractscalar jsonpath jsonpathroot jsonpathkey jsonpathsubscript
    array bracket
    """.split()
)

# SQLGlot leaves some built-ins as Anonymous depending on the dialect.
_ORACLE_FUNCTIONS = {
    "trunc",
    "to_char",
    "to_date",
    "to_timestamp",
    "to_number",
    "nvl",
    "nvl2",
    "months_between",
    "add_months",
    "listagg",
}
_BUILTINS = {
    "mysql": {"now", "curdate", "curtime", "sysdate", "weekday", "unix_timestamp", "date_format", "ifnull"},
    "postgres": {"now", "date_trunc", "to_timestamp", "to_char", "to_date", "to_number", "trunc"},
    "oracle": _ORACLE_FUNCTIONS,
    _DM8: _ORACLE_FUNCTIONS | {"ifnull", "now", "year", "month", "day"},
    "": {"varchar_format", "days", "year", "month", "day", "listagg", "trunc"},
    "sqlite": {"strftime", "julianday", "total", "ifnull", "group_concat"},
}


def is_read_only_query(command: str, dialect: str) -> bool:
    if not isinstance(command, str) or dialect not in _DIALECTS:
        return False
    # Executable comments and ambiguous quote escapes can make a server see
    # different SQL from the parser, depending on its compatibility settings.
    if re.search(r"/\*(?:[mM]?!|\+)|\\['\"\x60]|\x00", command):
        return False
    if dialect == "mysql" and re.search(r"--(?=\S)", command):
        return False

    try:
        syntax = _DIALECTS[dialect]
        grammar = Dialect.get_or_raise(syntax)
        tokens = grammar.tokenize(command)
        if tokens and tokens[-1].token_type == TokenType.SEMICOLON:
            tokens.pop()
        if not tokens or any(token.token_type == TokenType.SEMICOLON for token in tokens):
            return False
        statements = grammar.parser().parse(tokens, sql=command)
        if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.SetOperation, exp.Subquery)):
            return False
        for node in statements[0].walk():
            if isinstance(node, exp.Select) and not node.expressions:
                return False
            if isinstance(node, exp.Anonymous):
                if not isinstance(node.this, str) or node.name.lower() not in _BUILTINS[syntax]:
                    return False
            elif node.key not in _READ_NODES:
                return False
            if isinstance(node, exp.Column) and node.name.lower() == "nextval":
                return False
        return True
    except (SqlglotError, ValueError, RecursionError):
        return False


class ReadOnlySQLDatabase(SQLDatabase):
    """Guard the shared execution boundary used by the sync and async query tools."""

    def _execute(self, command, *args, **kwargs):
        if not is_read_only_query(command, self.dialect):
            # SQLDatabase.run_no_throw returns SQLAlchemyError to the agent for correction.
            raise SQLAlchemyError("Only one read-only SELECT with supported functions is allowed.")
        return super()._execute(command, *args, **kwargs)
