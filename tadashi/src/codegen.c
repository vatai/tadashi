/** @file
 * @author Emil Vatai
 */
/*
 * Modifications and additions: Emil VATAI, Riken
 *
 * All rights reserved.  Date: 2023-08-04
 *
 * Many functions in this file are copied from or based on:
 * https://repo.or.cz/pet.git/blob/HEAD:/pet_loopback.c
 *
 */

/*
 * Copyright 2022      Sven Verdoolaege. All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions
 * are met:
 *
 *    1. Redistributions of source code must retain the above
 *       copyright notice, this list of conditions and the following
 *       disclaimer.
 *
 *    2. Redistributions in binary form must reproduce the above
 *       copyright notice, this list of conditions and the following
 *       disclaimer in the documentation and/or other materials
 *       provided with the distribution.
 *
 * THIS SOFTWARE IS PROVIDED BY SVEN VERDOOLAEGE ''AS IS'' AND ANY
 * EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 * IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR
 * PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL SVEN VERDOOLAEGE OR
 * CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
 * SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
 * LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF
 * USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND
 * ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
 * OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT
 * OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF
 * SUCH DAMAGE.
 *
 * The views and conclusions contained in the software and
 * documentation are those of the authors and should not be
 * interpreted as representing official policies, either expressed or
 * implied, of Sven Verdoolaege.
 */

#include <limits.h>
#include <stdio.h>
#include <string.h>

#include <isl/ast.h>
#include <isl/ast_build.h>
#include <isl/id.h>
#include <isl/id_to_id.h>
#include <isl/map.h>
#include <isl/options.h>
#include <isl/printer.h>
#include <isl/schedule.h>
#include <isl/schedule_node.h>
#include <isl/set.h>
#include <isl/space.h>
#include <isl/union_map.h>
#include <isl/union_set.h>
#include <isl/val.h>
#include <pet.h>

#include "codegen.h"

#define INDENT_STEP 2
#define ITERATOR_FMT "_tadashi_%zu"
#define ITERATOR_NAME_SIZE 32
#define PRAGMA_MARK_PREFIX "pragma"

/* Call "fn" on each declared array in "scop" that has an exposed field
 * equal to "exposed".
 */
static void
foreach_declared_array(struct pet_scop *scop, int exposed,
                       void (*fn)(struct pet_array *array, void *user),
                       void *user) {
  int i;

  for (i = 0; i < scop->n_array; ++i) {
    struct pet_array *array = scop->arrays[i];

    if (array->declared && array->exposed == exposed)
      fn(array, user);
  }
}

/** foreach_declared_array callback that sets "indent"
 */
static void
set_indent(struct pet_array *array, void *user) {
  int *indent = user;

  *indent = 1;
}

/** Internal data structure for print_array().
 * `p` is the printer to print on.
 * `build` is the build for building expressions.
 */
struct print_array_data {
  isl_printer *p;
  isl_ast_build *build;
};

/* Print a declaration for "array' to data->p.
 *
 * The size of the array is obtained from the extent.
 * In particular, it is one more than the largest value
 * in every dimension.
 * Use data->build to build an AST expression for this size.
 * Just in case this AST expression contains any macro calls,
 * print all the corresponding macro definitions before printing
 * the actual declaration.
 */
static void
print_array(struct pet_array *array, void *user) {
  struct print_array_data *data = user;
  isl_val *one;
  isl_multi_pw_aff *size;
  isl_ast_expr *expr;

  one = isl_val_one(isl_set_get_ctx(array->extent));
  size = isl_set_max_multi_pw_aff(isl_set_copy(array->extent));
  size = isl_multi_pw_aff_add_constant_val(size, one);
  expr = isl_ast_build_access_from_multi_pw_aff(data->build, size);
  data->p = isl_ast_expr_print_macros(expr, data->p);
  data->p = isl_printer_start_line(data->p);
  data->p = isl_printer_print_str(data->p, array->element_type);
  data->p = isl_printer_print_str(data->p, " ");
  data->p = isl_printer_print_ast_expr(data->p, expr);
  data->p = isl_printer_print_str(data->p, ";");
  data->p = isl_printer_end_line(data->p);
  isl_ast_expr_free(expr);
}

/* Print "str" to "p" on a separate line.
 */
static __isl_give isl_printer *
print_str_on_line(__isl_take isl_printer *p, const char *str) {
  p = isl_printer_start_line(p);
  p = isl_printer_print_str(p, str);
  p = isl_printer_end_line(p);

  return p;
}

/* Print declarations for all declared arrays, putting the hidden (non-exposed)
 * ones in a separate scope.  Set "indent" if there are any such arrays and
 * therefore a separate scope was created.
 */
static __isl_give isl_printer *
print_declarations(__isl_take isl_printer *p, __isl_keep isl_ast_build *build,
                   struct pet_scop *scop, int *indent) {
  struct print_array_data data = {.p = p, .build = build};

  *indent = 0;

  foreach_declared_array(scop, 0, &set_indent, indent);

  foreach_declared_array(scop, 1, &print_array, &data);

  if (*indent) {
    p = print_str_on_line(p, "{");
    p = isl_printer_indent(p, INDENT_STEP);

    foreach_declared_array(scop, 0, &print_array, &data);
  }

  return p;
}

/* Close the scope created by print_declarations() if any,
 * i.e., if "indent" is set.
 */
static __isl_give isl_printer *
print_end_declarations(__isl_take isl_printer *p, int indent) {
  if (indent) {
    p = isl_printer_indent(p, -INDENT_STEP);
    p = print_str_on_line(p, "}");
  }

  return p;
}

/* Set up a mapping from statement names to the corresponding statements.
 * Each statement is attached as a user pointer to an identifier
 * with the same name as the statement.
 */
static __isl_give isl_id_to_id *
set_up_id2stmt(struct pet_scop *scop) {
  int i;
  isl_ctx *ctx;
  isl_id_to_id *id2stmt;

  ctx = isl_set_get_ctx(scop->context);
  id2stmt = isl_id_to_id_alloc(ctx, scop->n_stmt);

  for (i = 0; i < scop->n_stmt; ++i) {
    struct pet_stmt *stmt = scop->stmts[i];
    isl_id *tuple_id, *id;
    const char *name;

    tuple_id = isl_set_get_tuple_id(stmt->domain);
    name = isl_id_get_name(tuple_id);
    id = isl_id_alloc(ctx, name, stmt);
    id2stmt = isl_id_to_id_set(id2stmt, tuple_id, id);
  }

  return id2stmt;
}

/* Return the pet_stmt corresponding to "node", assuming it is a user node
 * in an AST generated by isl_ast_build_node_from_schedule and
 * looking up such statements in "id2stmt".
 *
 * A user node in an AST generated by isl_ast_build_node_from_schedule
 * performs a call to the statement.  That is, the statement name
 * is the first argument of the associated call expression.
 *
 * Extract this statement name and then look it up in "id2stmt".
 */
static struct pet_stmt *
node_stmt(__isl_keep isl_ast_node *node, isl_id_to_id *id2stmt) {
  isl_ast_expr *expr, *arg;
  isl_id *id;
  struct pet_stmt *stmt;

  expr = isl_ast_node_user_get_expr(node);
  arg = isl_ast_expr_get_op_arg(expr, 0);
  isl_ast_expr_free(expr);
  id = isl_ast_expr_get_id(arg);
  isl_ast_expr_free(arg);

  id = isl_id_to_id_get(id2stmt, id);
  stmt = isl_id_get_user(id);
  isl_id_free(id);

  return stmt;
}

/* pet_stmt_build_ast_exprs callback for transforming
 * the index expression "index" of the reference with identifier "ref_id".
 *
 * In particular, pullback "index" over the function in "user".
 */
static __isl_give isl_multi_pw_aff *
pullback_index(__isl_take isl_multi_pw_aff *index, __isl_keep isl_id *ref_id,
               void *user) {
  isl_pw_multi_aff *fn = user;

  fn = isl_pw_multi_aff_copy(fn);
  return isl_multi_pw_aff_pullback_pw_multi_aff(index, fn);
}

/* isl_id_set_free_user callback for freeing
 * a user pointer of type isl_id_to_ast_expr.
 */
static void
free_isl_id_to_ast_expr(void *user) {
  isl_id_to_ast_expr *id_to_ast_expr = user;

  isl_id_to_ast_expr_free(id_to_ast_expr);
}

/* This callback is called on each leaf node of the AST generated
 * by isl_ast_build_node_from_schedule.
 * "node" is the generated leaf node.
 * "build" is the build within which the leaf node is generated.
 *
 * Obtain the schedule at the point where the leaf node is generated.
 * This is known to apply to a single statement, the one for which
 * the leaf node is being generated.
 * It is also known to map statement instances to unique elements
 * in the target space.  This means the inverse mapping is single-valued and
 * can be converted to a function.  Use this function to reformulate
 * all index expressions to refer to the schedule dimensions
 * when generating AST expressions for all accesses
 * in pet_stmt_build_ast_exprs.
 *
 * Attach the generated AST expressions, keyed off the corresponding
 * reference identifiers, to the AST node as an annotation.
 * This annotation will be retrieved in peek_ref2expr().
 */
static __isl_give isl_ast_node *
at_domain(__isl_take isl_ast_node *node, __isl_keep isl_ast_build *build,
          void *user) {
  isl_id_to_id *id2stmt = user;
  isl_id *id;
  struct pet_stmt *stmt;
  isl_map *schedule;
  isl_pw_multi_aff *reverse;
  isl_id_to_ast_expr *ref2expr;

  stmt = node_stmt(node, id2stmt);

  schedule = isl_map_from_union_map(isl_ast_build_get_schedule(build));
  reverse = isl_pw_multi_aff_from_map(isl_map_reverse(schedule));
  ref2expr = pet_stmt_build_ast_exprs(stmt, build, &pullback_index, reverse,
                                      NULL, NULL);
  isl_pw_multi_aff_free(reverse);

  id = isl_id_alloc(isl_ast_node_get_ctx(node), NULL, ref2expr);
  id = isl_id_set_free_user(id, &free_isl_id_to_ast_expr);
  node = isl_ast_node_set_annotation(node, id);
  return node;
}

/* Return the generated AST expressions, keyed off the corresponding
 * reference identifiers, that were attached to "node"
 * as an annotation in at_domain().
 */
static __isl_keep isl_id_to_ast_expr *
peek_ref2expr(__isl_keep isl_ast_node *node) {
  isl_id *id;
  isl_id_to_ast_expr *ref2expr;

  id = isl_ast_node_get_annotation(node);
  ref2expr = isl_id_get_user(id);
  isl_id_free(id);

  return ref2expr;
}

/* isl_id_to_ast_expr_foreach callback that prints the definitions of the macros
 * called by "expr".
 */
static isl_stat
expr_print_macros(__isl_take isl_id *id, __isl_take isl_ast_expr *expr,
                  void *user) {
  isl_printer **p = user;

  *p = isl_ast_expr_print_macros(expr, *p);

  isl_id_free(id);
  isl_ast_expr_free(expr);

  return isl_stat_non_null(*p);
}

/* If "node" is a user node, then print the definitions of the macros
 * that get called in the AST expressions attached to the node.
 */
static isl_bool
node_print_macros(__isl_keep isl_ast_node *node, void *user) {
  isl_id_to_ast_expr *ref2expr;

  if (isl_ast_node_get_type(node) != isl_ast_node_user)
    return isl_bool_true;

  ref2expr = peek_ref2expr(node);
  if (isl_id_to_ast_expr_foreach(ref2expr, &expr_print_macros, user) < 0)
    return isl_bool_error;

  return isl_bool_false;
}

/* Print the definitions of the macros that get called by "node".
 * This includes any macros that get called in the AST expressions
 * attached to the user nodes.
 */
static __isl_give isl_printer *
print_macros(__isl_take isl_printer *p, __isl_keep isl_ast_node *node) {
  if (isl_ast_node_foreach_descendant_top_down(node, &node_print_macros, &p) <
      0)
    return isl_printer_free(p);
  p = isl_ast_node_print_macros(node, p);
  return p;
}

/* Print the body of the statement corresponding to user node "node" to "p".
 */
static __isl_give isl_printer *
print_user(__isl_take isl_printer *p, __isl_take isl_ast_print_options *options,
           __isl_keep isl_ast_node *node, void *user) {
  isl_id_to_id *id2stmt = user;
  struct pet_stmt *stmt;
  isl_id_to_ast_expr *ref2expr;

  stmt = node_stmt(node, id2stmt);
  ref2expr = peek_ref2expr(node);

  p = pet_stmt_print_body(stmt, p, ref2expr);

  isl_ast_print_options_free(options);

  return p;
}

static int
get_num_threads_from_pragma_parallel(__isl_take isl_id *id) {
  const int failure = -1;
  if (!id)
    return failure;
  const char *id_name = isl_id_get_name(id);
  int num_threads;
  int rv = sscanf(id_name, "pragma_parallel_%d", &num_threads);
  isl_id_free(id);
  return rv == 1 ? num_threads : failure;
}

static __isl_give isl_printer *
print_iterator_declaration(__isl_take isl_printer *p,
                           __isl_keep isl_ast_expr *iter) {
  isl_ctx *ctx = isl_printer_get_ctx(p);
  p = isl_printer_print_str(p, isl_options_get_ast_iterator_type(ctx));
  p = isl_printer_print_str(p, " ");
  return isl_printer_print_ast_expr(p, iter);
}

static __isl_give isl_printer *
print_for(__isl_take isl_printer *p, __isl_take isl_ast_print_options *options,
          __isl_keep isl_ast_node *for_node, void *user) {
  isl_ast_expr *iter = isl_ast_node_for_get_iterator(for_node);
  isl_ast_expr *init = isl_ast_node_for_get_init(for_node);
  isl_ast_expr *cond = isl_ast_node_for_get_cond(for_node);
  isl_ast_expr *inc = isl_ast_node_for_get_inc(for_node);
  isl_ast_node *body = isl_ast_node_for_get_body(for_node);

  isl_id *annotation = isl_ast_node_get_annotation(for_node);

  int num_threads = get_num_threads_from_pragma_parallel(annotation);
  if (num_threads != -1) {
    char pragma_line[LINE_MAX];
    if (num_threads)
      snprintf(pragma_line, sizeof(pragma_line),
               "#pragma omp parallel for num_threads(%d)\n", num_threads);
    else
      snprintf(pragma_line, sizeof(pragma_line), "#pragma omp parallel for\n");
    p = isl_printer_print_str(p, pragma_line);
  }

  p = isl_printer_start_line(p);
  p = isl_printer_indent(p, INDENT_STEP);
  p = isl_printer_print_str(p, "for(");
  p = print_iterator_declaration(p, iter);
  p = isl_printer_print_str(p, " = ");
  p = isl_printer_print_ast_expr(p, init);
  p = isl_printer_print_str(p, "; ");
  p = isl_printer_print_ast_expr(p, cond);
  p = isl_printer_print_str(p, "; ");
  p = isl_printer_print_ast_expr(p, iter);
  p = isl_printer_print_str(p, " += ");
  p = isl_printer_print_ast_expr(p, inc);
  p = isl_printer_print_str(p, ")");
  p = isl_printer_end_line(p);
  p = isl_ast_node_print(body, p, options);
  p = isl_printer_indent(p, -INDENT_STEP);

  isl_ast_expr_free(iter);
  isl_ast_expr_free(init);
  isl_ast_expr_free(cond);
  isl_ast_expr_free(inc);
  isl_ast_node_free(body);
  return p;
}

static int
has_prefix(const char *str, const char *prefix) {
  return !strncmp(str, prefix, strlen(prefix));
}

/* isl_ast_node_map_descendant_bottom_up callback: annotate the `for`
 * loops of the iterator of a marked band with the name of the mark.
 * "user" is the id of the mark, whose user pointer is that iterator
 * (see store_pragma_iterator).
 */
static __isl_give isl_ast_node *
annotate_band_loop(__isl_take isl_ast_node *node, void *user) {
  isl_id *mark_id = user;
  if (isl_ast_node_get_type(node) != isl_ast_node_for)
    return node;
  isl_ast_expr *iterator = isl_ast_node_for_get_iterator(node);
  isl_id *id = isl_ast_expr_id_get_id(iterator);
  int is_band_loop = id == isl_id_get_user(mark_id);
  isl_id_free(id);
  isl_ast_expr_free(iterator);
  if (!is_band_loop)
    return node;
  isl_ctx *ctx = isl_ast_node_get_ctx(node);
  isl_id *annotation = isl_id_alloc(ctx, isl_id_get_name(mark_id), NULL);
  return isl_ast_node_set_annotation(node, annotation);
}

/* Copy the name of a `pragma` mark of the schedule tree to the
 * annotations of the loops generated for the band below the mark,
 * since the printer has no access to the schedule tree.
 *
 * The AST generator may put these loops inside `if`s and blocks, may
 * generate several of them, and generates none if the band has a
 * single iteration: the loops are identified by their iterator, which
 * is stored in the id of the mark (see store_pragma_iterator).
 */
__isl_give isl_ast_node *
after_mark(__isl_take isl_ast_node *mark_node, __isl_keep isl_ast_build *build,
           void *user) {
  isl_id *mark_id = isl_ast_node_mark_get_id(mark_node);
  if (!has_prefix(isl_id_get_name(mark_id), PRAGMA_MARK_PREFIX)) {
    isl_id_free(mark_id);
    return mark_node;
  }
  isl_ast_node *band_node = isl_ast_node_mark_get_node(mark_node);
  isl_ast_node_free(mark_node);
  band_node = isl_ast_node_map_descendant_bottom_up(
      band_node, annotate_band_loop, mark_id);
  isl_id_free(mark_id);
  return band_node;
}

/*
 * The tiles which have all factor points for some iteration of the
 * jammed loop, as `{ [outer..., tile] }`, given the schedule points
 * `{ [outer..., tile, jammed, point] }`.
 *
 * The result is an intersection of projections and not a set
 * difference, because isl replaces an isolated set by its convex hull.
 */
static __isl_give isl_set *
full_tiles(__isl_take isl_set *points, int factor) {
  isl_size point = isl_set_dim(points, isl_dim_set) - 1;
  isl_set *full = isl_set_copy(points);
  full = isl_set_project_out(full, isl_dim_set, point, 1);
  for (int offset = 0; offset < factor; offset++) {
    isl_set *present = isl_set_copy(points);
    present = isl_set_fix_si(present, isl_dim_set, point, offset);
    present = isl_set_project_out(present, isl_dim_set, point, 1);
    full = isl_set_intersect(full, present);
  }
  isl_set_free(points);
  return isl_set_project_out(full, isl_dim_set, point - 1, 1);
}

/*
 * The AST build option which generates tiles, given as
 * `{ [outer..., tile] }`, separately from the other tiles of the band
 * with space band.
 */
static __isl_give isl_union_set *
isolate_option(__isl_take isl_set *tiles, __isl_take isl_space *band) {
  isl_size num_outer = isl_set_dim(tiles, isl_dim_set) - 1;
  isl_map *map = isl_map_from_range(tiles);
  map = isl_map_move_dims(map, isl_dim_in, 0, isl_dim_out, 0, num_outer);
  if (isl_space_has_tuple_id(band, isl_dim_set)) {
    isl_id *label = isl_space_get_tuple_id(band, isl_dim_set);
    map = isl_map_set_tuple_id(map, isl_dim_out, label);
  }
  isl_space_free(band);
  isl_set *option = isl_set_set_tuple_name(isl_map_wrap(map), "isolate");
  return isl_union_set_from_set(option);
}

/*
 * Generate the part isolated, given as `{ [outer..., band] }`, of
 * the band node separately from the rest.
 */
static __isl_give isl_schedule_node *
isolate(__isl_take isl_schedule_node *node, __isl_take isl_set *isolated) {
  isl_space *band = isl_schedule_node_band_get_space(node);
  isl_union_set *options = isl_schedule_node_band_get_ast_build_options(node);
  options = isl_union_set_union(options, isolate_option(isolated, band));
  return isl_schedule_node_band_set_ast_build_options(node, options);
}

static int
is_mark(__isl_keep isl_schedule_node *node, const char *prefix) {
  if (isl_schedule_node_get_type(node) != isl_schedule_node_mark)
    return 0;
  isl_id *id = isl_schedule_node_mark_get_id(node);
  int is_prefixed = has_prefix(isl_id_get_name(id), prefix);
  isl_id_free(id);
  return is_prefixed;
}

/* The iterator of the loops at schedule depth "depth", NULL if there
 * is none (a mark below the innermost band).
 */
static __isl_give isl_id *
iterator_at(__isl_keep isl_id_list *iterators, isl_size depth) {
  if (depth >= isl_id_list_n_id(iterators))
    return NULL;
  return isl_id_list_get_at(iterators, depth);
}

static void
free_iterator(void *user) {
  isl_id_free(user);
}

/* An id with the name of "mark_id" which owns "iterator" as its user. */
static __isl_give isl_id *
mark_id_with_iterator(__isl_keep isl_id *mark_id, __isl_take isl_id *iterator) {
  isl_ctx *ctx = isl_id_get_ctx(mark_id);
  isl_id *id = isl_id_alloc(ctx, isl_id_get_name(mark_id), iterator);
  // isl returns the same id for the same name and user: it already owns one.
  if (isl_id_get_free_user(id))
    isl_id_free(iterator);
  return isl_id_set_free_user(id, free_iterator);
}

/* isl_schedule_map_schedule_node_bottom_up callback: store the
 * iterator of the loops of the band below a `pragma` mark in its id.
 *
 * The AST build can not tell this iterator: its schedule space lacks
 * the dimensions of the outer loops with a single iteration.
 */
static __isl_give isl_schedule_node *
store_pragma_iterator(__isl_take isl_schedule_node *node, void *user) {
  isl_id_list *iterators = user;
  if (!is_mark(node, PRAGMA_MARK_PREFIX))
    return node;
  isl_id *id = isl_schedule_node_mark_get_id(node);
  isl_size depth = isl_schedule_node_get_schedule_depth(node);
  isl_id *iterator = iterator_at(iterators, depth);
  isl_id *with_iterator = mark_id_with_iterator(id, iterator);
  isl_id_free(id);
  node = isl_schedule_node_delete(node);
  return isl_schedule_node_insert_mark(node, with_iterator);
}

/* Is innermost the last of num_loops directly nested bands with a
 * single member?
 */
static int
is_loop_nest(__isl_keep isl_schedule_node *innermost, int num_loops) {
  isl_schedule_node *node = isl_schedule_node_copy(innermost);
  int is_nest = 1;
  for (int i = 0; is_nest && i < num_loops; i++) {
    is_nest = isl_schedule_node_get_type(node) == isl_schedule_node_band &&
              isl_schedule_node_band_n_member(node) == 1;
    if (is_nest)
      node = isl_schedule_node_parent(node);
  }
  isl_schedule_node_free(node);
  return is_nest;
}

/* The values of the schedule at the child of loop, as
 * `{ [outer..., loop] }`.
 */
static __isl_give isl_set *
schedule_points(__isl_keep isl_schedule_node *loop) {
  isl_schedule_node *child = isl_schedule_node_get_child(loop, 0);
  isl_union_map *prefix = isl_schedule_node_get_prefix_schedule_relation(child);
  isl_schedule_node_free(child);
  return isl_set_from_union_set(isl_union_map_range(prefix));
}

/* Does the innermost loop of points only take values between 0 and
 * factor - 1, i.e. can it be unrolled?
 */
static int
has_factor_points(__isl_keep isl_set *points, int factor) {
  isl_size point = isl_set_dim(points, isl_dim_set) - 1;
  isl_set *expected = isl_set_copy(points);
  expected = isl_set_lower_bound_si(expected, isl_dim_set, point, 0);
  expected = isl_set_upper_bound_si(expected, isl_dim_set, point, factor - 1);
  int is_bounded = isl_set_is_subset(points, expected) == isl_bool_true;
  isl_set_free(expected);
  return is_bounded;
}

/* Isolate the full tiles of the tile loop two levels above the point
 * loop node, and unroll the point loop (without guards) in them; the
 * other tiles are generated after them.
 */
static __isl_give isl_schedule_node *
unroll_full_tiles(__isl_take isl_schedule_node *node, int factor) {
  isl_set *tiles = full_tiles(schedule_points(node), factor);
  isl_set *points = isl_set_add_dims(isl_set_copy(tiles), isl_dim_set, 2);
  node = isl_schedule_node_band_member_set_isolate_ast_loop_type(
      node, 0, isl_ast_loop_unroll);
  node = isolate(node, points);
  node = isolate(isl_schedule_node_ancestor(node, 2), tiles);
  return isl_schedule_node_grandchild(node, 0, 0);
}

/* isl_schedule_map_schedule_node_bottom_up callback: replace an
 * `unroll_and_jam` mark by the AST build options of unroll-and-jam.
 *
 * The mark is dropped if later transformations changed the loops
 * around it: the generated code is then correct, but not unrolled.
 */
static __isl_give isl_schedule_node *
apply_unroll_and_jam(__isl_take isl_schedule_node *node, void *user) {
  if (!is_mark(node, "unroll_and_jam"))
    return node;
  int factor = 0;
  isl_id *id = isl_schedule_node_mark_get_id(node);
  sscanf(isl_id_get_name(id), "unroll_and_jam_%d", &factor);
  isl_id_free(id);
  node = isl_schedule_node_delete(node);
  if (!is_loop_nest(node, 3))
    return node;
  isl_set *points = schedule_points(node);
  int is_point_loop = has_factor_points(points, factor);
  isl_set_free(points);
  return is_point_loop ? unroll_full_tiles(node, factor) : node;
}

/* Turn the marks of the schedule tree into what the AST generator
 * needs.  The pragma iterators are stored first, because isl does not
 * modify the tree above an isolated band.
 */
static __isl_give isl_schedule *
prepare_marks(__isl_take isl_schedule *schedule,
              __isl_keep isl_id_list *iterators) {
  schedule = isl_schedule_map_schedule_node_bottom_up(
      schedule, store_pragma_iterator, iterators);
  return isl_schedule_map_schedule_node_bottom_up(schedule,
                                                  apply_unroll_and_jam, NULL);
}

/* isl_union_map_foreach_map callback: track max output dim across all maps. */
static isl_stat
_max_map_out_dim(__isl_take isl_map *map, void *user) {
  isl_size *max_dim = (isl_size *)user;
  isl_size d = isl_map_dim(map, isl_dim_out);
  if (d > *max_dim)
    *max_dim = d;
  isl_map_free(map);
  return isl_stat_ok;
}

/* Return the number of schedule dimensions required to name every loop level
 * in "schedule", i.e. the maximum output dimension of any per-statement map
 * in the schedule's union map. */
static size_t
_schedule_num_iterators(__isl_keep isl_schedule *schedule) {
  isl_union_map *umap = isl_schedule_get_map(schedule);
  isl_size max_dim = 0;
  isl_union_map_foreach_map(umap, _max_map_out_dim, &max_dim);
  isl_union_map_free(umap);
  return max_dim < 0 ? 0 : (size_t)max_dim;
}

/* The names of the loop iterators: `_tadashi_<schedule depth>`. */
static __isl_give isl_id_list *
iterator_names(__isl_keep isl_schedule *schedule) {
  isl_ctx *ctx = isl_schedule_get_ctx(schedule);
  size_t num_iterators = _schedule_num_iterators(schedule);
  isl_id_list *iterators = isl_id_list_alloc(ctx, num_iterators);
  for (size_t i = 0; i < num_iterators; i++) {
    char buffer[ITERATOR_NAME_SIZE];
    snprintf(buffer, sizeof(buffer), ITERATOR_FMT, i);
    isl_id *id = isl_id_alloc(ctx, buffer, NULL);
    iterators = isl_id_list_add(iterators, id);
  }
  return iterators;
}

__isl_give isl_printer *
codegen(__isl_take isl_printer *p, __isl_keep struct pet_scop *scop,
        __isl_take isl_schedule *schedule) {

  int indent;
  isl_ast_build *build;
  isl_ast_node *node;
  isl_ast_print_options *print_options;
  isl_id_to_id *id2stmt;
  isl_ctx *ctx = isl_printer_get_ctx(p);
  isl_options_set_ast_always_print_block(ctx, 1);
  id2stmt = set_up_id2stmt(scop);
  build = isl_ast_build_alloc(ctx);
  build = isl_ast_build_set_at_each_domain(build, at_domain, id2stmt);
  build = isl_ast_build_set_after_each_mark(build, after_mark, NULL);
  isl_id_list *iterators = iterator_names(schedule);
  schedule = prepare_marks(schedule, iterators);
  build = isl_ast_build_set_iterators(build, iterators);
  node = isl_ast_build_node_from_schedule(build, schedule);
  print_options = isl_ast_print_options_alloc(ctx);
  print_options =
      isl_ast_print_options_set_print_user(print_options, print_user, id2stmt);
  print_options =
      isl_ast_print_options_set_print_for(print_options, print_for, NULL);

  // this puts stuff to the beginning of the line
  p = isl_printer_set_indent_prefix(p, "");

  p = print_str_on_line(p, "#pragma scop");
  p = isl_printer_indent(p, INDENT_STEP);
  p = print_declarations(p, build, scop, &indent);
  p = print_macros(p, node);
  p = isl_ast_node_print(node, p, print_options);
  p = print_end_declarations(p, indent);
  p = isl_printer_indent(p, -INDENT_STEP);
  p = print_str_on_line(p, "#pragma endscop");
  isl_ast_node_free(node);
  isl_ast_build_free(build);
  isl_id_to_id_free(id2stmt);
  return p;
}
