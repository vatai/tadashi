/** @file */
#include <assert.h>
#include <isl/ast_type.h>
#include <limits.h>

#include <isl/aff.h>
#include <isl/ctx.h>
#include <isl/id.h>
#include <isl/local_space.h>
#include <isl/map.h>
#include <isl/schedule.h>
#include <isl/schedule_node.h>
#include <isl/set.h>
#include <isl/space.h>
#include <isl/union_map.h>
#include <isl/union_set.h>
#include <isl/val.h>

#include <pet.h>

#include "transformations.h"

#define LABEL_BUFFER_SIZE 100

/**
 * Insert a context node with param_idx to be less than
 * limit.
 *
 * @param node Node of the schedule tree
 * @param param_idx Parameter index
 * @param limit Upper limit for parameter specified by param_idx
 * @returns Node pointing to the node below the context
 */
isl_schedule_node *
limit_param_with_context(isl_schedule_node *node, int param_idx, int limit) {
  isl_id *param;
  isl_multi_union_pw_aff *mupa;
  isl_space *space;
  isl_multi_aff *ma;
  isl_aff *var, *val;
  isl_ctx *ctx = isl_schedule_node_get_ctx(node);
  mupa = isl_schedule_node_band_get_partial_schedule(node);
  param = isl_multi_union_pw_aff_get_dim_id(mupa, isl_dim_param, param_idx);
  mupa = isl_multi_union_pw_aff_free(mupa); // ???
  space = isl_space_unit(ctx);
  space = isl_space_add_dims(space, isl_dim_set, 1);
  space = isl_space_set_dim_id(space, isl_dim_set, 0, param);
  ma = isl_multi_aff_identity_on_domain_space(isl_space_copy(space));
  var = isl_multi_aff_get_at(ma, 0);
  ma = isl_multi_aff_free(ma);
  val = isl_aff_val_on_domain_space(space, isl_val_int_from_si(ctx, limit));
  isl_set *context = isl_aff_le_set(var, val);
  node = isl_schedule_node_insert_context(node, context);
  return isl_schedule_node_first_child(node);
}

static __isl_give isl_schedule_node *
split_and_sel_labels(__isl_take isl_schedule_node *node, const char **label,
                     int dim, const char *str) {
  isl_multi_union_pw_aff *mupa;
  char buffer[LABEL_BUFFER_SIZE];
  for (int i = 0; i < dim; i++) {
    if (i)
      node = isl_schedule_node_first_child(node);
    if (i < dim - 1)
      node = isl_schedule_node_band_split(node, 1);
    mupa = isl_schedule_node_band_get_partial_schedule(node);
    snprintf(buffer, sizeof(buffer), "%s_tile%dd_%s", label[i], dim, str);
    mupa = isl_multi_union_pw_aff_set_tuple_name(mupa, isl_dim_out, buffer);
    node = isl_schedule_node_delete(node);
    node = isl_schedule_node_insert_partial_schedule(node, mupa);
  }
  for (int i = 0; i < dim - 1; i++)
    node = isl_schedule_node_parent(node);
  return node;
}

__isl_give isl_schedule_node *
tile_Nd(__isl_take isl_schedule_node *node, int N, int *sizes,
        const char **labels) {
  isl_multi_union_pw_aff *mupa;
  isl_ctx *ctx = isl_schedule_node_get_ctx(node);
  isl_space *space = isl_schedule_node_band_get_space(node);
  space = isl_space_add_dims(space, isl_dim_out, N - 1);
  isl_multi_val *mv = isl_multi_val_zero(isl_space_copy(space));
  isl_union_pw_aff_list *upas = isl_union_pw_aff_list_alloc(ctx, N);
  for (int i = 0; i < N; i++) {
    isl_val *v = isl_val_int_from_si(ctx, sizes[i]);
    mv = isl_multi_val_set_at(mv, i, v);
    mv = isl_multi_val_set_dim_name(mv, isl_dim_out, i, "foo");
    mupa = isl_schedule_node_band_get_partial_schedule(node);
    if (isl_multi_union_pw_aff_has_tuple_id(mupa, isl_dim_out))
      labels[i] = isl_multi_union_pw_aff_get_tuple_name(mupa, isl_dim_out);
    else
      labels[i] = "";
    isl_union_pw_aff *upa = isl_multi_union_pw_aff_get_at(mupa, 0);
    mupa = isl_multi_union_pw_aff_free(mupa);
    upas = isl_union_pw_aff_list_add(upas, upa);
    node = isl_schedule_node_delete(node);
  }
  mupa = isl_multi_union_pw_aff_from_union_pw_aff_list(space, upas);
  node = isl_schedule_node_insert_partial_schedule(node, mupa);
  node = isl_schedule_node_band_tile(node, mv);
  return node;
}

/**
 * 1D loop tiling.
 *
 * @param node The band node which represents the loop which will be tiled
 * @param tile_size Size of (number of iterations in) one tile
 * @returns Transformed schedule tree node
 */
__isl_give isl_schedule_node *
tadashi_tile_1d(__isl_take isl_schedule_node *node, int tile_size) {
  const char *label[1];
  node = tile_Nd(node, 1, &tile_size, label);
  node = split_and_sel_labels(node, label, 1, "outer");
  node = isl_schedule_node_first_child(node);
  node = split_and_sel_labels(node, label, 1, "inner");
  node = isl_schedule_node_parent(node);
  return node;
}

/**
 * 2D loop tiling.
 *
 * @param node The band node which represents the loop which will be tiled
 * @param size1 Dim1 tile size
 * @param size2 Dim2 tile size
 * @returns Transformed schedule tree node
 */
isl_schedule_node *
tadashi_tile_2d(isl_schedule_node *node, int size1, int size2) {
  int sizes[] = {size1, size2};
  const char *label[2];
  node = tile_Nd(node, 2, sizes, label);
  node = isl_schedule_node_first_child(node);
  node = split_and_sel_labels(node, label, 2, "inner");
  node = isl_schedule_node_parent(node);
  node = split_and_sel_labels(node, label, 2, "outer");
  return node;
}

/**
 * 3D loop tiling.
 *
 * @param node The band node which represents the loop which will be tiled
 * @param size1 Dim1 tile size
 * @param size2 Dim2 tile size
 * @param size3 Dim3 tile size
 * @returns Transformed schedule tree node
 */
isl_schedule_node *
tadashi_tile_3d(isl_schedule_node *node, int size1, int size2, int size3) {
  int sizes[] = {size1, size2, size3};
  const char *label[3];
  node = tile_Nd(node, 3, sizes, label);
  node = isl_schedule_node_first_child(node);
  node = split_and_sel_labels(node, label, 3, "inner");
  node = isl_schedule_node_parent(node);
  node = split_and_sel_labels(node, label, 3, "outer");
  return node;
}

/**
 * Loop interchange.
 *
 * @param node The band node which will be swapped with it's only child
 * @returns Transformed schedule tree node
 */
isl_schedule_node *
tadashi_interchange(isl_schedule_node *node) {
  isl_multi_union_pw_aff *mupa;
  mupa = isl_schedule_node_band_get_partial_schedule(node);
  node = isl_schedule_node_delete(node);
  node = isl_schedule_node_first_child(node);
  node = isl_schedule_node_insert_partial_schedule(node, mupa);
  return node;
}

__isl_give isl_union_set_list *
_fuse_get_filters(isl_schedule_node **node, __isl_take isl_union_set *filter,
                  int idx1, int idx2) {
  isl_union_set_list *filters;
  isl_ctx *ctx = isl_schedule_node_get_ctx(*node);
  isl_size size = isl_schedule_node_n_children(*node) - 1;
  filters = isl_union_set_list_alloc(ctx, size);
  for (int i = 0; i < size; i++) {
    isl_union_set *f;
    if (i >= idx2) {
      *node = isl_schedule_node_child(*node, i + 1);
      f = isl_schedule_node_filter_get_filter(*node);
      *node = isl_schedule_node_parent(*node);
    } else if (i == idx1) {
      f = filter;
    } else { // i < idx2
      *node = isl_schedule_node_child(*node, i);
      f = isl_schedule_node_filter_get_filter(*node);
      *node = isl_schedule_node_parent(*node);
    }
    filters = isl_union_set_list_insert(filters, i, f);
  }
  return filters;
}

__isl_give isl_schedule_node *
_fuse_insert_outer_shorter_sequence(__isl_take isl_schedule_node *node,
                                    int idx1, int idx2) {
  // Insert new sequence node with **one less filter nodes** above the
  // original sequence node. The inner, original sequence has the
  // original number of filters, with all but 2 being empty. Location
  // is at the new node.

  isl_union_set_list *filters;
  isl_union_set *filter;
  node = isl_schedule_node_child(node, idx1);
  filter = isl_schedule_node_filter_get_filter(node);
  node = isl_schedule_node_parent(node);
  node = isl_schedule_node_child(node, idx2);
  filter =
      isl_union_set_union(filter, isl_schedule_node_filter_get_filter(node));
  node = isl_schedule_node_parent(node);
  filters = _fuse_get_filters(&node, filter, idx1, idx2);
  node = isl_schedule_node_insert_sequence(node, filters);
  return node;
}

static int
_child_starts_with_band(__isl_keep isl_schedule_node *node, int pos) {
  isl_schedule_node *child = isl_schedule_node_get_child(node, pos);
  child = isl_schedule_node_first_child(child);
  int is_band = isl_schedule_node_get_type(child) == isl_schedule_node_band;
  isl_schedule_node_free(child);
  return is_band;
}

static __isl_give isl_multi_union_pw_aff *
_zero_schedule(__isl_take isl_union_set *domain) {
  isl_ctx *ctx = isl_union_set_get_ctx(domain);
  isl_multi_val *zero = isl_multi_val_zero(isl_space_set_alloc(ctx, 0, 1));
  return isl_multi_union_pw_aff_multi_val_on_domain(domain, zero);
}

/**
 * Take the schedule of the loop directly below a filter.
 *
 * @param node The filter node
 * @param[out] mupa The schedule of the (deleted) band below \p node,
 * restricted to the filter; zero if there is no band, i.e. statements outside
 * of the loops they are fused with run in iteration 0
 * @returns The filter node
 */
static __isl_give isl_schedule_node *
_pop_schedule_below_filter(__isl_take isl_schedule_node *node,
                           isl_multi_union_pw_aff **mupa) {
  isl_union_set *filter = isl_schedule_node_filter_get_filter(node);
  node = isl_schedule_node_first_child(node);
  if (isl_schedule_node_get_type(node) != isl_schedule_node_band) {
    *mupa = _zero_schedule(filter);
    return isl_schedule_node_parent(node);
  }
  *mupa = isl_schedule_node_band_get_partial_schedule(node);
  *mupa = isl_multi_union_pw_aff_reset_tuple_id(*mupa, isl_dim_out);
  *mupa = isl_multi_union_pw_aff_intersect_domain(*mupa, filter);
  node = isl_schedule_node_delete(node);
  return isl_schedule_node_parent(node);
}

/**
 * Fuse all the children of a sequence (or set) into one loop.
 *
 * @param node The sequence (or set) node; at least one child has to start
 * with a band
 * @returns The new band node, above the sequence
 */
__isl_give isl_schedule_node *
tadashi_full_fuse(__isl_take isl_schedule_node *node) {
  isl_size num_children = isl_schedule_node_n_children(node);
  isl_multi_union_pw_aff *mupa = NULL;
  int num_bands = 0;
  for (isl_size pos = 0; pos < num_children; pos++) {
    isl_multi_union_pw_aff *tmp;
    num_bands += _child_starts_with_band(node, pos);
    node = isl_schedule_node_child(node, pos);
    node = _pop_schedule_below_filter(node, &tmp);
    node = isl_schedule_node_parent(node);
    mupa = mupa ? isl_multi_union_pw_aff_union_add(mupa, tmp) : tmp;
  }
  assert(num_bands > 0);
  mupa = isl_multi_union_pw_aff_set_tuple_name(mupa, isl_dim_out, "Fused");
  node = isl_schedule_node_insert_partial_schedule(node, mupa);
  node = isl_schedule_node_first_child(node);
  node = isl_schedule_node_sequence_splice_children(node);
  node = isl_schedule_node_parent(node);
  return node;
}

/**
 * Fuse two children of a sequence (or set) into one loop.
 *
 * @param node The sequence (or set) node
 * @param idx1 Index of the first child
 * @param idx2 Index of the second child; at least one of the two has to start
 * with a band
 * @returns The sequence node, with one child less
 *
 * A sequence with the two filters replaced by their union is inserted above
 * \p node, and the copy of \p node below the union is fused completely.
 */
__isl_give isl_schedule_node *
tadashi_fuse(__isl_take isl_schedule_node *node, int idx1, int idx2) {
  assert(0 <= idx1 && idx1 < isl_schedule_node_n_children(node));
  assert(0 <= idx2 && idx2 < isl_schedule_node_n_children(node));

  if (2 == isl_schedule_node_n_children(node))
    return tadashi_full_fuse(node);
  node = _fuse_insert_outer_shorter_sequence(node, idx1, idx2);
  node = isl_schedule_node_child(node, idx1);
  node = isl_schedule_node_first_child(node);
  node = tadashi_full_fuse(node);
  node = isl_schedule_node_parent(node);
  node = isl_schedule_node_parent(node);
  node = isl_schedule_node_sequence_splice_children(node);
  return node;
}

/**
 * Collect the domains for each child node in the given interval.
 *
 * @param[in,out] node Pointer to a node
 *
 * @param[in] begin Beginning of the interval (inclusive).
 *
 * @param[in] end End of the interval (exclusive).
 *
 * @returns A list of domains (of type union sets) for children \c
 * begin to \c end of \c node.
 */
static __isl_give isl_union_set_list *
alloc_half_list(isl_schedule_node **node, int begin, int end) {
  isl_ctx *ctx = isl_schedule_node_get_ctx(*node);
  isl_union_set_list *list = isl_union_set_list_alloc(ctx, end - begin);
  for (int pos = begin; pos < end; pos++) {
    *node = isl_schedule_node_child(*node, pos);
    isl_union_set *domain = isl_schedule_node_filter_get_filter(*node);
    list = isl_union_set_list_add(list, domain);
    *node = isl_schedule_node_parent(*node);
  }
  return list;
  // return isl_union_set_list_union(list);
}

int
tadashi_valid_full_split(__isl_keep isl_schedule_node *node) {
  enum isl_schedule_node_type node_type;
  node_type = isl_schedule_node_get_parent_type(node);
  // Parent is a band node.
  if (isl_schedule_node_band != node_type)
    return 0;
  // This is a sequence or set node.
  node_type = isl_schedule_node_get_type(node);
  if (node_type != isl_schedule_node_sequence &&
      node_type != isl_schedule_node_set)
    return 0;
  return 1;
}

/* A sequence directly below a child of a sequence is spliced into the outer
 * one. Not done for a set: its children must not get ordered by a sequence. */
static __isl_give isl_schedule_node *
_flatten_into_parent_sequence(__isl_take isl_schedule_node *node) {
  if (isl_schedule_node_get_type(node) != isl_schedule_node_sequence)
    return node;
  if (isl_schedule_node_get_parent_type(node) != isl_schedule_node_filter)
    return node;
  node = isl_schedule_node_parent(node);
  int pos = isl_schedule_node_get_child_position(node);
  if (isl_schedule_node_get_parent_type(node) != isl_schedule_node_sequence)
    return isl_schedule_node_first_child(node);
  node = isl_schedule_node_parent(node);
  return isl_schedule_node_sequence_splice_child(node, pos);
}

__isl_give isl_schedule_node *
tadashi_full_split(__isl_take isl_schedule_node *node) {
  assert(tadashi_valid_full_split(node));
  isl_multi_union_pw_aff *mupa;
  node = isl_schedule_node_parent(node);
  mupa = isl_schedule_node_band_get_partial_schedule(node);
  node = isl_schedule_node_delete(node);
  isl_size num_children = isl_schedule_node_n_children(node);
  for (int pos = 0; pos < num_children; pos++) {
    isl_multi_union_pw_aff *tmp;
    node = isl_schedule_node_child(node, pos);
    isl_union_set *domain = isl_schedule_node_filter_get_filter(node);
    tmp = isl_multi_union_pw_aff_intersect_domain(
        isl_multi_union_pw_aff_copy(mupa), domain);
    node = isl_schedule_node_first_child(node);
    node = isl_schedule_node_insert_partial_schedule(node, tmp);
    node = isl_schedule_node_parent(node);
    node = isl_schedule_node_parent(node);
  }
  isl_multi_union_pw_aff_free(mupa);
  return _flatten_into_parent_sequence(node);
}

/**
 * Check if (partial) split can be performed.
 *
 * @param node The \p node where the split would be performed.
 *
 * @param split The index of the first child of \p node that will
 * belong to the second "half" of the split.
 *
 * @returns The true only if \p node is a sequence/set, has has a band node
 * as a parent.
 */
int
tadashi_valid_split(__isl_keep isl_schedule_node *node, int split) {
  enum isl_schedule_node_type type;
  type = isl_schedule_node_get_type(node);
  // The node is a sequence or set node
  if (type != isl_schedule_node_sequence && type != isl_schedule_node_set)
    return 0;
  // 1 <= split <= n-1
  int num_children = isl_schedule_node_n_children(node);
  if (!(0 < split && split < num_children))
    return 0;
  // Parent is a band node.
  type = isl_schedule_node_get_parent_type(node);
  if (type != isl_schedule_node_band)
    return 0;
  return 1;
}

/**
 * (Partial) split transformation.
 *

 * @param node The node where the split would be performed.
 *
 * @param split The index of the first child which will belong to the
 * second "half" of the split.
 *
 * @returns Transformed schedule tree node.
 *
 * If the sequence \p node has \c N children: \c c[0], \c c[1], ...,
 * \c c[N], then the first loop will contain \c c[0], ..., \p
 * c[split-1], and the second loop will have \c c[split], ..., \c
 * c[N-1].
 *
 */
__isl_give isl_schedule_node *
tadashi_split(__isl_take isl_schedule_node *node, int split_idx) {
  isl_union_set_list *filters, *left, *right;
  isl_union_set *lefts, *rights;
  assert(tadashi_valid_split(node, split_idx));
  isl_size num_children = isl_schedule_node_n_children(node);

  left = alloc_half_list(&node, 0, split_idx);
  lefts = isl_union_set_list_union(left);
  filters = isl_union_set_list_from_union_set(lefts);

  right = alloc_half_list(&node, split_idx, num_children);
  rights = isl_union_set_list_union(right);
  filters = isl_union_set_list_add(filters, rights);

  node = isl_schedule_node_parent(node);
  node = isl_schedule_node_insert_sequence(node, filters);

  return node;
}

/**
 * Swap two children of a sequence.
 *
 * @param node The sequence node
 * @param idx1 Index of the first child
 * @param idx2 Index of the second child
 * @returns The sequence node with the two children swapped
 *
 * A sequence with the reordered filters is inserted above \p node. isl
 * restricts each copy of the original sequence to the single child selected by
 * the filter above it, i.e. the copies vanish.
 */
__isl_give isl_schedule_node *
tadashi_swap(__isl_take isl_schedule_node *node, int idx1, int idx2) {
  assert(isl_schedule_node_get_type(node) == isl_schedule_node_sequence);
  isl_size num_children = isl_schedule_node_n_children(node);
  assert(0 <= idx1 && idx1 < num_children && 0 <= idx2 && idx2 < num_children);
  isl_union_set_list *filters = alloc_half_list(&node, 0, num_children);
  filters = isl_union_set_list_swap(filters, idx1, idx2);
  return isl_schedule_node_insert_sequence(node, filters);
}

isl_schedule_node *
tadashi_scale(isl_schedule_node *node, long val) {
  isl_ctx *ctx = isl_schedule_node_get_ctx(node);
  isl_space *space = isl_schedule_node_band_get_space(node);
  isl_val *v = isl_val_int_from_si(ctx, val);
  isl_val_list *vl = isl_val_list_from_val(v);
  isl_multi_val *mv = isl_multi_val_from_val_list(space, vl);
  node = isl_schedule_node_band_scale(node, mv);
  return node;
}

static __isl_give isl_schedule_node *
_tadashi_shift(__isl_take isl_schedule_node *node,
               __isl_give isl_pw_aff *(*fn)(__isl_keep isl_set_list *sets,
                                            isl_size set_loop_idx, int pa_idx,
                                            long coeff, long value),
               int pa_idx, long coeff, long value) {
  isl_multi_union_pw_aff *mupa;
  isl_union_pw_aff *upa;
  isl_union_set *upa_domain;
  isl_set_list *pa_domains;
  isl_id *id = NULL;
  isl_ctx *ctx = isl_schedule_node_get_ctx(node);
  mupa = isl_schedule_node_band_get_partial_schedule(node);
  assert(isl_multi_union_pw_aff_size(mupa) == 1);
  if (isl_multi_union_pw_aff_has_tuple_id(mupa, isl_dim_out))
    id = isl_multi_union_pw_aff_get_tuple_id(mupa, isl_dim_out);
  upa = isl_multi_union_pw_aff_get_at(mupa, 0);
  mupa = isl_multi_union_pw_aff_free(mupa);
  upa_domain = isl_union_pw_aff_domain(upa); // takes upa
  pa_domains = isl_union_set_get_set_list(upa_domain);
  upa_domain = isl_union_set_free(upa_domain);
  upa = isl_union_pw_aff_empty_ctx(ctx);
  isl_size num_sets = isl_set_list_n_set(pa_domains);
  for (isl_size set_idx = 0; set_idx < num_sets; set_idx++) {
    isl_pw_aff *pa = fn(pa_domains, set_idx, pa_idx, coeff, value);
    upa = isl_union_pw_aff_add_pw_aff(upa, pa);
  }
  pa_domains = isl_set_list_free(pa_domains);
  mupa = isl_multi_union_pw_aff_from_union_pw_aff(upa);
  if (id)
    mupa = isl_multi_union_pw_aff_set_tuple_id(mupa, isl_dim_out, id);
  return isl_schedule_node_band_shift(node, mupa);
}

static __isl_give isl_pw_aff *
__mul_pa_int(__isl_take isl_pw_aff *pa, long coeff) {
  isl_ctx *ctx = isl_pw_aff_get_ctx(pa);
  isl_set *set = isl_pw_aff_domain(isl_pw_aff_copy(pa));
  isl_val *v = isl_val_int_from_si(ctx, coeff);
  return isl_pw_aff_mul(pa, isl_pw_aff_val_on_domain(set, v));
}

static __isl_give isl_pw_aff *
_partial_pa_val(__isl_take isl_set_list *sets, isl_size set_loop_idx,
                int pa_idx, long val, long _) {
  isl_set *set = isl_set_list_get_at(sets, set_loop_idx);
  isl_ctx *ctx = isl_set_get_ctx(set);
  if (set_loop_idx != pa_idx)
    val = 0;
  return isl_pw_aff_val_on_domain(set, isl_val_int_from_si(ctx, val));
}

__isl_give isl_schedule_node *
tadashi_full_shift_val(__isl_take isl_schedule_node *node, long val) {
  isl_multi_union_pw_aff *mupa;
  isl_union_pw_aff *upa;
  isl_union_set *domain;
  isl_id *id = NULL;
  isl_ctx *ctx = isl_schedule_node_get_ctx(node);
  mupa = isl_schedule_node_band_get_partial_schedule(node);
  if (isl_multi_union_pw_aff_has_tuple_id(mupa, isl_dim_out))
    id = isl_multi_union_pw_aff_get_tuple_id(mupa, isl_dim_out);
  assert(isl_multi_union_pw_aff_dim(mupa, isl_dim_out) == 1);
  upa = isl_multi_union_pw_aff_get_at(mupa, 0);
  mupa = isl_multi_union_pw_aff_free(mupa);
  domain = isl_union_pw_aff_domain(upa);
  upa = isl_union_pw_aff_val_on_domain(domain, isl_val_int_from_si(ctx, val));
  mupa = isl_multi_union_pw_aff_from_union_pw_aff(upa);
  if (id)
    mupa = isl_multi_union_pw_aff_set_tuple_id(mupa, isl_dim_out, id);
  return isl_schedule_node_band_shift(node, mupa);
}

__isl_give isl_schedule_node *
tadashi_partial_shift_val(__isl_take isl_schedule_node *node, int pa_idx,
                          long val) {
  return _tadashi_shift(node, _partial_pa_val, pa_idx, val, 0);
}

static __isl_give isl_pw_aff *
_full_pa_var(__isl_take isl_set_list *sets, isl_size set_loop_idx, int pa_idx,
             long coeff, long id_idx) {
  isl_set *set = isl_set_list_get_at(sets, set_loop_idx);
  isl_space *space = isl_set_get_space(set);
  isl_local_space *ls = isl_local_space_from_space(space); //
  set = isl_set_free(set);
  isl_pw_aff *pa = isl_pw_aff_var_on_domain(ls, isl_dim_out, id_idx); //
  return __mul_pa_int(pa, coeff);
}

static __isl_give isl_pw_aff *
_partial_pa_var(__isl_take isl_set_list *sets, isl_size set_loop_idx,
                int pa_idx, long coeff, long id_idx) {
  if (set_loop_idx != pa_idx) {
    isl_set *set = isl_set_list_get_at(sets, set_loop_idx);
    isl_val *zero = isl_val_zero(isl_set_get_ctx(set));
    return isl_pw_aff_val_on_domain(set, zero);
  }
  return _full_pa_var(sets, set_loop_idx, pa_idx, coeff, id_idx);
}

__isl_give isl_schedule_node *
tadashi_full_shift_var(__isl_take isl_schedule_node *node, long var_idx,
                       long coeff) {
  return _tadashi_shift(node, _full_pa_var, 0, coeff, var_idx);
}

__isl_give isl_schedule_node *
tadashi_partial_shift_var(__isl_take isl_schedule_node *node, int pa_idx,
                          long id_idx, long coeff) {
  return _tadashi_shift(node, _partial_pa_var, pa_idx, coeff, id_idx);
}

static __isl_give isl_pw_aff *
_full_pa_param(__isl_take isl_set_list *sets, isl_size set_loop_idx, int pa_idx,
               long coeff, long param_idx) {
  isl_set *set = isl_set_list_get_at(sets, set_loop_idx);
  isl_space *space = isl_set_get_space(set);
  isl_id *id = isl_space_get_dim_id(space, isl_dim_param, param_idx);
  space = isl_space_free(space);
  isl_pw_aff *pa = isl_pw_aff_param_on_domain_id(set, id);
  return __mul_pa_int(pa, coeff);
}

static __isl_give isl_pw_aff *
_partial_pa_param(__isl_keep isl_set_list *sets, isl_size set_loop_idx,
                  int pa_idx, long coeff, long param_idx) {
  if (set_loop_idx != pa_idx) {
    isl_set *set = isl_set_list_get_at(sets, set_loop_idx);
    isl_val *zero = isl_val_zero(isl_set_get_ctx(set));
    return isl_pw_aff_val_on_domain(set, zero);
  }
  return _full_pa_param(sets, set_loop_idx, pa_idx, coeff, param_idx);
}

__isl_give isl_schedule_node *
tadashi_full_shift_param(__isl_take isl_schedule_node *node, long param_idx,
                         long coeff) {
  return _tadashi_shift(node, _full_pa_param, 0, coeff, param_idx);
}

__isl_give isl_schedule_node *
tadashi_partial_shift_param(__isl_take isl_schedule_node *node, int pa_idx,
                            long param_idx, long coeff) {
  return _tadashi_shift(node, _partial_pa_param, pa_idx, coeff, param_idx);
}

/**
 * Skew a loop by the loop directly below it.
 *
 * @param node The band node, with a band node as its only child
 * @param coeff Multiple of the child's schedule added to the schedule of \p
 * node
 * @returns Transformed schedule tree node
 *
 * Tile loops are scaled (they count iterations, not tiles), hence for tile
 * loops `t1`, `t2` of sizes `s1`, `s2` the result is `s1 * t1 + coeff * s2 *
 * t2`: \p coeff = 1 gives the wavefront `t1 + t2` only for square tiles.
 */
__isl_give isl_schedule_node *
tadashi_skew(__isl_take isl_schedule_node *node, long coeff) {
  isl_ctx *ctx = isl_schedule_node_get_ctx(node);
  isl_schedule_node *child = isl_schedule_node_get_child(node, 0);
  isl_multi_union_pw_aff *shift, *mupa;
  shift = isl_schedule_node_band_get_partial_schedule(child);
  isl_schedule_node_free(child);
  isl_val *multiple = isl_val_int_from_si(ctx, coeff);
  shift = isl_multi_union_pw_aff_scale_val(shift, multiple);
  shift = isl_multi_union_pw_aff_reset_tuple_id(shift, isl_dim_out);
  mupa = isl_schedule_node_band_get_partial_schedule(node);
  if (isl_multi_union_pw_aff_has_tuple_id(mupa, isl_dim_out)) {
    isl_id *id = isl_multi_union_pw_aff_get_tuple_id(mupa, isl_dim_out);
    shift = isl_multi_union_pw_aff_set_tuple_id(shift, isl_dim_out, id);
  }
  isl_multi_union_pw_aff_free(mupa);
  return isl_schedule_node_band_shift(node, shift);
}

__isl_give isl_schedule_node *
tadashi_set_parallel(__isl_take isl_schedule_node *node, int num_threads) {
  isl_ctx *ctx = isl_schedule_node_get_ctx(node);
  char pragma[LINE_MAX];
  snprintf(pragma, sizeof(pragma), "pragma_parallel_%d", num_threads);
  return isl_schedule_node_insert_mark(node, isl_id_read_from_str(ctx, pragma));
}
// sink & order?

__isl_give isl_schedule_node *
tadashi_set_loop_opt(__isl_take isl_schedule_node *node, int pos, int opt) {
  return isl_schedule_node_band_member_set_ast_loop_type(
      node, pos, (enum isl_ast_loop_type)opt);
}

/**
 * The tiles of the band three levels above \p leaf which have all
 * \p factor points for some iteration of the jammed loop, as
 * `{ [outer..., tile] }`.
 *
 * The schedule dimensions at \p leaf are `[outer..., tile, jammed, point]`.
 * The result is an intersection of projections and not a set
 * difference, because isl replaces an isolated set by its convex hull.
 */
static __isl_give isl_set *
full_tiles(__isl_keep isl_schedule_node *leaf, int factor) {
  isl_union_map *prefix = isl_schedule_node_get_prefix_schedule_relation(leaf);
  isl_set *points = isl_set_from_union_set(isl_union_map_range(prefix));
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

/**
 * The AST build option which generates \p tiles, given as
 * `{ [outer..., tile] }`, separately from the other tiles of the band
 * with space \p band.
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

/**
 * Generate the part \p isolated, given as `{ [outer..., band] }`, of
 * the band \p node separately from the rest.
 */
static __isl_give isl_schedule_node *
isolate(__isl_take isl_schedule_node *node, __isl_take isl_set *isolated) {
  isl_space *band = isl_schedule_node_band_get_space(node);
  isl_union_set *options = isl_schedule_node_band_get_ast_build_options(node);
  options = isl_union_set_union(options, isolate_option(isolated, band));
  return isl_schedule_node_band_set_ast_build_options(node, options);
}

/**
 * Unroll-and-jam: unroll \p factor iterations of a loop into the body
 * of the loop below it.
 *
 * The loop is tiled with \p factor and its point loop is moved below
 * the next loop.  Full tiles are isolated and only their point loop is
 * unrolled (without guards); the other tiles are generated after them.
 *
 * @param node Band node above a band node
 * @param factor Number of unrolled iterations
 * @returns The tile loop (at the position of \p node)
 */
__isl_give isl_schedule_node *
tadashi_unroll_and_jam(__isl_take isl_schedule_node *node, int factor) {
  node = tadashi_tile_1d(node, factor);
  node = tadashi_interchange(isl_schedule_node_first_child(node));
  node = isl_schedule_node_band_member_set_isolate_ast_loop_type(
      node, 0, isl_ast_loop_unroll);
  node = isl_schedule_node_first_child(node);
  isl_set *tiles = full_tiles(node, factor);
  isl_set *points = isl_set_add_dims(isl_set_copy(tiles), isl_dim_set, 2);
  node = isolate(isl_schedule_node_parent(node), points);
  return isolate(isl_schedule_node_ancestor(node, 2), tiles);
}
