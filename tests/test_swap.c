/// TRANSFORMATION: 0, 3, "SWAP", 0, 1
/// #include <stdlib.h>
///
/// void f(size_t N, double A[N][N], double B[N][N], double C[N][N],
///        double D[N][N]) {
/// #pragma scop
///   for(int _tadashi_0 = 0; _tadashi_0 < N; _tadashi_0 += 1)
///     for(int _tadashi_1 = 1; _tadashi_1 < N; _tadashi_1 += 1)
///       {
///         B[_tadashi_0][_tadashi_1] = (A[_tadashi_0][_tadashi_1 - 1] + 1);
///         A[_tadashi_0][_tadashi_1] = (D[_tadashi_0][_tadashi_1] * 2);
///         C[_tadashi_0][_tadashi_1] = B[_tadashi_0][_tadashi_1];
///       }
/// #pragma endscop
/// }
///
/// legality=True
#include <stdlib.h>

void f(size_t N, double A[N][N], double B[N][N], double C[N][N],
       double D[N][N]) {
#pragma scop
  for (size_t t = 0; t < N; t++)
    for (size_t i = 1; i < N; i++) {
      A[t][i] = D[t][i] * 2;
      B[t][i] = A[t][i - 1] + 1;
      C[t][i] = B[t][i];
    }
#pragma endscop
}
