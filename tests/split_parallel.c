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
