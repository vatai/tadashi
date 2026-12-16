/// TRANSFORMATION: 0, 1, "TILE_2D", 32, 32
/// TRANSFORMATION: 0, 1, "SKEW", 1
/// TRANSFORMATION: 0, 2, "SET_PARALLEL", 0
/// #include <stdlib.h>
///
/// void f(size_t N, double A[N][N]) {
/// #pragma scop
///   #define min(x,y)    ((x) < (y) ? (x) : (y))
///   #define max(x,y)    ((x) > (y) ? (x) : (y))
///   #define floord(n,d) (((n)<0) ? -((-(n)+(d)-1)/(d)) : (n)/(d))
///   for(int _tadashi_0 = 0; _tadashi_0 < 2 * N - 1; _tadashi_0 += 32)
/// #pragma omp parallel for
///     for(int _tadashi_1 = max(0, 32 * floord(-N + _tadashi_0, 32) + 32); _tadashi_1 <= min(N - 1, _tadashi_0 + 30); _tadashi_1 += 32)
///       for(int _tadashi_2 = max(0, -_tadashi_0 + _tadashi_1 + 1); _tadashi_2 <= min(31, N - _tadashi_0 + _tadashi_1 - 1); _tadashi_2 += 1)
///         for(int _tadashi_3 = max(0, -_tadashi_1 + 1); _tadashi_3 <= min(31, N - _tadashi_1 - 1); _tadashi_3 += 1)
///           A[_tadashi_0 - _tadashi_1 + _tadashi_2][_tadashi_1 + _tadashi_3] = (A[_tadashi_0 - _tadashi_1 + _tadashi_2 - 1][_tadashi_1 + _tadashi_3] + A[_tadashi_0 - _tadashi_1 + _tadashi_2][_tadashi_1 + _tadashi_3 - 1]);
/// #pragma endscop
/// }
///
/// legality=True
/// legality=True
/// legality=True
#include <stdlib.h>

void f(size_t N, double A[N][N]) {
#pragma scop
  for (size_t i = 1; i < N; i++)
    for (size_t j = 1; j < N; j++)
      A[i][j] = A[i - 1][j] + A[i][j - 1];
#pragma endscop
}
